# CRF 翻译部署文档（Oracle Linux 9.8，Docker 单容器，接入 OneLogin 服务器）

本文档说明如何把 CRF 翻译部署到 OneLogin 所在的服务器上，通过 `https://<门户域名>/translator/` 访问。部署用 `docker run`，不使用 docker compose。

测试环境和正式环境各部署在自己的 OneLogin 服务器上，步骤和命令相同。下文的 `<门户域名>` 按环境填写：

| 环境 | `<门户域名>`               | 访问地址                                        |
| ---- | -------------------------- | ----------------------------------------------- |
| 测试 | `onelogin-tst.hengrui.com` | `https://onelogin-tst.hengrui.com/translator/` |
| 正式 | `onelogin.hengrui.com`     | `https://onelogin.hengrui.com/translator/`     |

应用配置里没有要填门户域名的项。两个环境分别准备数据库密码、大模型网关的 API Key 和系统管理员名单。

OneLogin 已经按它的部署文档（`OneLogin/deploy/deploy.md`）部署好：Docker 已安装，`onelogin-nginx` 容器在监听 8001 端口。本文不再重复这些步骤。

## 1. 部署结构

```
浏览器 ──HTTPS 443──▶ 公司统一反向代理 ──HTTP──▶ <服务器内网IP>:8001 ─▶ 容器 onelogin-nginx
                                                                             │  Docker 网络 onelogin
                                                     ┌───────────────────────┴───────────────────┐
                                                     ▼ /translator/                              ▼ 其余路径
                                     容器 translator（FastAPI + 前端 + 翻译队列）          容器 onelogin
                                                     │  Docker 网络 translator
                                                     ▼
                                     容器 translator-mysql（MySQL 8.4）
                                     数据目录 /data/translator/mysql
```

- 应用容器 `translator`：一个进程同时提供接口、前端页面和翻译任务队列。翻译任务通过公司大模型网关翻译，BabelDOC 在容器里解析和生成 PDF。**只能运行一个实例、一个 worker**：任务队列和术语库的写锁都在进程内，多实例会重复执行同一个任务。
- 数据库容器 `translator-mysql`：项目、全局术语库与项目术语库、翻译任务记录。和 OneLogin 的 `onelogin-mysql` 分开，互不影响。
- 应用容器同时加入两个 Docker 网络：`translator`（访问自己的 MySQL）和 `onelogin`（让 `onelogin-nginx` 能访问它）。应用和 MySQL 都不对外开端口。
- `onelogin-nginx` 把 `/translator/` 开头的请求带着前缀原样转给应用，应用通过配置 `BASE_PATH=/translator` 处理这个前缀。公司代理不需要改。
- HTTPS 证书和域名由公司统一反向代理负责。

宿主机目录约定：

| 路径                             | 用途                                                       |
| -------------------------------- | ---------------------------------------------------------- |
| `/opt/translator`                | 项目源码（用于构建镜像和运行备份脚本）                     |
| `/etc/translator/translator.env` | 应用配置，权限 600                                         |
| `/etc/translator/mysql.env`      | MySQL 配置，权限 600                                       |
| `/data/translator/mysql`         | MySQL 数据目录                                             |
| `/data/translator/data`          | 应用数据：上传的 PDF、译文 PDF、术语快照（容器内 `/data`） |
| `/data/translator/backup`        | 数据库和术语快照的备份                                     |

以下命令都以 root 执行（或在命令前加 `sudo`）。

## 2. 部署前准备

### 2.1 服务器

- CPU 架构必须是 `x86_64`（`uname -m` 查看）。BabelDOC 用的是恒瑞 fork，`vendor/wheels/` 里只有 Linux x86_64 的 wheel（`docs/adr/0002-使用恒瑞-babeldoc-fork.md`）。
- 内存：在开发机上翻译 101 页的 CRF，应用进程加翻译子进程的峰值内存约 1.8 GB。任务一次只跑一个，在 OneLogin 已占用的基础上至少再空出 3 GB。页数更多或版面更复杂的文件会用得更多，上线后用 `docker stats` 观察。
- 磁盘：
  - 镜像约 1.5 GB（估算：Python 依赖约 0.9 GB，BabelDOC 模型和字体约 0.34 GB）。构建时还需要同样多的临时空间。
  - `/data/translator/data`：保留 30 天内上传的 PDF 和译文 PDF。单个文件最大 500 MB；一个 101 页的 CRF 原文、双语对照和纯译文加起来约 2.3 MB，按实际使用量规划。
  - 上传过程中，一个 500 MB 的文件会在容器的 `/tmp`（位于容器可写层，也就是 Docker 的数据目录）和 `/data/tmp` 各临时占用一份空间。
- CPU：BabelDOC 解析版面时会用满多个核，2 核以上即可，核数越多翻译越快。

### 2.2 网络访问

运行时，应用容器需要能访问：

| 目标                                 | 端口 | 用途                     |
| ------------------------------------ | ---- | ------------------------ |
| 公司翻译接口 `ai-translate.hengrui.com` | 443 | 按术语翻译时，给术语库里查不到的项提供译法（`TRANSLATE_MODE=term`，默认） |
| 公司大模型网关 `llmaas.hengrui.com`  | 443  | 大模型翻译（OpenAI 兼容接口），只在 `TRANSLATE_MODE=llm` 时调用 |
| OneLogin 容器 `onelogin`（Docker 网络 `onelogin` 内） | 8000 | 认出当前登录的员工，判断是不是系统管理员（ADR 0008） |

在服务器上构建镜像时，还需要访问：

| 目标                         | 端口 | 用途                                                                                      |
| ---------------------------- | ---- | ----------------------------------------------------------------------------------------- |
| `repository-tst.hengrui.com` | 443  | 公司 Harbor 的 Docker Hub 代理（项目 `docker-proxy`），拉取 `node`、`python`、`mysql` 镜像 |
| `nexus.hengrui.com`          | 443  | 公司 Nexus 的 npm 代理和 PyPI 代理，安装前端和后端依赖                                    |

镜像源、npm 源和 PyPI 源已经写在 `Dockerfile` 里（`BASE_REGISTRY`、`NPM_REGISTRY`、`PIP_INDEX_URL` 三个构建参数），和 OneLogin 用的是同一套，都允许匿名访问。

服务器不需要访问外网：BabelDOC 的版面模型和字体用离线资源包打进镜像（第 3 节），babeldoc 本身用仓库里的 wheel，镜像里也不安装 Debian 系统包。

### 2.3 公司反向代理

上传的 PDF 最大 500 MB，翻译任务创建后在后台运行，页面每隔几秒查询一次进度。请反向代理的管理方确认 `<门户域名>` 这条转发规则：

- 请求体上限不小于 600 MB，否则大文件上传会返回 413；
- 读超时和发送超时不小于 600 秒，否则大文件上传或下载会被中断。

### 2.4 账号和密钥

准备好下面这些，写进第 6.2 节的应用配置：

- 公司翻译接口的账号、密码和 `captchaVerification`。
- 公司大模型网关的 API Key。默认的按术语翻译不调用大模型，但 `OPENAI_BASE_URL`、`OPENAI_API_KEY`、`OPENAI_MODEL` 仍是必填项，缺了应用启动失败。生产环境和测试环境用不同的 Key。
- 系统管理员的邮箱（他们在 OneLogin 登录用的邮箱）。

## 3. 在开发机上准备离线资源包

BabelDOC 需要版面分析模型、字体、CMap 和 tiktoken 编码文件，默认在首次运行时从 GitHub、Hugging Face、ModelScope 下载。服务器不能访问外网，所以在开发机上把它们打成离线资源包，随源码一起上传，构建镜像时恢复。

在开发机（Windows PowerShell）的项目根目录执行：

```powershell
cd C:\Users\zhouek\Work\SelfProject\Translator
uv sync
uv run babeldoc --warmup                     # 开发机上还没有资源时先下载
Remove-Item deploy\offline-assets\*.zip -ErrorAction SilentlyContinue
uv run babeldoc --generate-offline-assets deploy\offline-assets
Get-ChildItem deploy\offline-assets          # 只有一个 offline_assets_<哈希>.zip，约 200 MB
```

- `.gitignore` 忽略了 `deploy/offline-assets/*.zip`，资源包不进 git 仓库，每台开发机要自己生成。
- 目录里只能有一个资源包，构建时会恢复这一个。
- 资源包和 babeldoc 版本对应。babeldoc 换成新的上游版本时要重新生成；只升级恒瑞 fork（`0.7.1+hengrui.N`）时不用重新生成，fork 的资源版本和上游 0.7.1 相同。

## 4. 上传项目代码

在开发机上打包源码，排除本地依赖、构建产物、本地数据和本地的 `.env`（其中有本地密钥，不能带到服务器）：

```powershell
cd C:\Users\zhouek\Work\SelfProject\Translator
tar --exclude=node_modules --exclude=.venv --exclude=frontend/dist --exclude=__pycache__ `
    --exclude=.env --exclude=.git --exclude=.forks --exclude=.agents --exclude=.pytest_cache `
    --exclude=data --exclude=*.pdf -czf ..\translator-src.tar.gz .
```

包里要有 `vendor/wheels/` 下的两个 wheel 和 `deploy/offline-assets/` 下的资源包，整个包大约 240 MB。

上传到服务器后解压：

```bash
mkdir -p /opt/translator
tar -xzf /tmp/translator-src.tar.gz -C /opt/translator
chmod +x /opt/translator/scripts/backup.sh /opt/translator/docker/entrypoint.sh
```

## 5. 构建镜像

镜像标签建议使用日期或版本号，不用 `latest`，方便升级后回退。下文以 `translator:20261214` 为例。

```bash
cd /opt/translator
docker build -t translator:20261214 .
docker pull repository-tst.hengrui.com/docker-proxy/library/mysql:8.4
```

构建过程：

1. 用 Node 构建前端。
2. 在 Python 镜像里按 `uv.lock` 导出依赖清单，从公司 PyPI 代理安装，并校验每个文件的哈希。babeldoc 从 `vendor/wheels/` 安装。装完会导入一次 BabelDOC、OpenCV、ONNX Runtime 等本地扩展，缺系统库时构建直接失败。
3. 创建普通用户 `translator`（uid 10001），以这个用户恢复离线资源包。容器以这个用户运行。

## 6. 编写配置文件

```bash
mkdir -p /etc/translator /data/translator/mysql /data/translator/data /data/translator/backup
chmod 700 /etc/translator
# 应用容器以 uid 10001 运行，数据目录要让它可写
chown 10001:10001 /data/translator/data
```

### 6.1 MySQL 配置 `/etc/translator/mysql.env`

```bash
cat > /etc/translator/mysql.env <<'EOF'
MYSQL_ROOT_PASSWORD=<root 密码>
MYSQL_DATABASE=translator
MYSQL_USER=translator
MYSQL_PASSWORD=<密码>
EOF
chmod 600 /etc/translator/mysql.env
```

密码只用字母和数字，可用 `openssl rand -hex 16` 生成。`MYSQL_PASSWORD` 会写进应用的 `DATABASE_URL`，`@ : / ? # %` 这类字符必须做 URL 编码，否则连接失败。

### 6.2 应用配置 `/etc/translator/translator.env`

以项目根目录的 `.env.example` 为模板：

```bash
cp /opt/translator/.env.example /etc/translator/translator.env
chmod 600 /etc/translator/translator.env
vi /etc/translator/translator.env
```

改成下面这样（尖括号里的值换成实际值）：

```
DATABASE_URL=mysql+pymysql://translator:<MYSQL_PASSWORD>@translator-mysql:3306/translator?charset=utf8mb4
OPENAI_BASE_URL=https://llmaas.hengrui.com/v1
OPENAI_API_KEY=<大模型网关的 API Key>
OPENAI_MODEL=deepseek-v4.1-flash
OPENAI_REASONING_EFFORT=none
OPENAI_TIMEOUT=60
TRANSLATE_QPS=16
TRANSLATE_MODE=term
HR_TRANSLATE_USERNAME=<翻译接口账号>
HR_TRANSLATE_PASSWORD=<翻译接口密码>
HR_TRANSLATE_CAPTCHA_VERIFICATION=<captchaVerification>
MAX_PAGES_PER_PART=50
MIN_TEXT_LENGTH=1
BABELDOC_EXPAND_BEFORE_SHRINK=true
BABELDOC_MERGE_CELL_LINES=true
BABELDOC_GLOSSARY_IGNORE_WHITESPACE=true
BABELDOC_KEEP_GLOSSARIES_WITH_AUTO_EXTRACT=true
BABELDOC_KEEP_PAGE_MARKS=true
MAX_UPLOAD_MB=500
APP_VERSION=CRF Translation V0.0.1
FILE_RETENTION_DAYS=30
DATA_DIR=/data
BASE_PATH=/translator
ADMIN_EMAILS=<系统管理员邮箱，多个用英文逗号分隔>
ONELOGIN_USERINFO_URL=http://onelogin:8000/api/userinfo
AUTH_DISABLED=false
TZ=Asia/Shanghai
```

| 变量                            | 必填 | 默认值                   | 说明                                                                                                                                                         |
| ------------------------------- | ---- | ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `DATABASE_URL`                  | 是   | 无                       | MySQL 连接串。主机名 `translator-mysql` 是 MySQL 容器名，需带 `?charset=utf8mb4`                                                                             |
| `OPENAI_BASE_URL`               | 是   | 无                       | 大模型网关地址（OpenAI 兼容接口，到 `/v1` 为止）                                                                                                             |
| `OPENAI_API_KEY`                | 是   | 无                       | 大模型网关的 API Key                                                                                                                                         |
| `OPENAI_MODEL`                  | 是   | 无                       | 模型名，当前为 `deepseek-v4.1-flash`                                                                                                                         |
| `OPENAI_REASONING_EFFORT`       | 否   | `none`                   | 原样作为 `reasoning_effort` 发给模型，`none` 表示关闭思考                                                                                                    |
| `OPENAI_TIMEOUT`                | 否   | `60`                     | 单次大模型请求的超时秒数。超时后 SDK 自动重试（最多 2 次）                                                                                                   |
| `TRANSLATE_QPS`                 | 否   | `16`                     | 每秒最多请求大模型的次数，同时也是并发请求数；网关返回 429 限流时调低                                                                                        |
| `TRANSLATE_MODE` | 否 | `term` | 翻译方式（ADR 0007）。`term`：按术语翻译，按版面把文档切成一项一项，译法来自研究名称、项目术语库、全局术语库，都查不到的调公司的翻译接口，不用大模型；`llm`：原来的方式，BabelDOC 按文本块交给大模型翻译并自动抽取术语，新方式稳定后删除 |
| `HR_TRANSLATE_USERNAME` | `term` 时是 | 无 | 公司翻译接口（`https://ai-translate.hengrui.com`）的账号 |
| `HR_TRANSLATE_PASSWORD` | `term` 时是 | 无 | 翻译接口的密码 |
| `HR_TRANSLATE_CAPTCHA_VERIFICATION` | `term` 时是 | 无 | 登录翻译接口时的 `captchaVerification` |
| `HR_TRANSLATE_BASE_URL` | 否 | `https://ai-translate.hengrui.com/admin-api/system` | 翻译接口地址，登录和翻译分别在后面加 `/auth/login`、`/translate/text` |
| `HR_TRANSLATE_CONCURRENCY` | 否 | `16` | 同时进行的翻译接口请求数 |
| `HR_TRANSLATE_SCENE`、`HR_TRANSLATE_TYPE`、`HR_TRANSLATE_SOURCE`、`HR_TRANSLATE_IS_CACHE` | 否 | `3`、`1`、`BEeMI2LBTA`、`true` | 原样作为翻译接口的 `scene`、`type`、`source`、`isCache` 参数 |
| `MAX_PAGES_PER_PART`            | 否   | `50`                     | BabelDOC 分段处理的页数，不能小于 50                                                                                                                         |
| `MIN_TEXT_LENGTH`               | 否   | `1`                      | 少于这个字符数的文本不翻译。BabelDOC 自带默认值是 5，会漏掉 Sex、Unit、Yes 这类短字段名                                                                      |
| `BABELDOC_EXPAND_BEFORE_SHRINK` | 否   | `true`                   | 译文放不下原文框时，先保持字号往右、往下扩框（不越过表格线），仍放不下才缩小字号。设为 `false` 恢复 BabelDOC 原本的做法（先缩字号，表格里的短标签会变得很小） |
| `BABELDOC_MERGE_CELL_LINES` | 否 | `true` | 表格单元格里折成多行的文字合成一段再翻译。设为 `false` 时每行单独翻译，窄列表头（如折成 Star / t / Dat / e 的 Start Date）会译成碎片 |
| `BABELDOC_GLOSSARY_IGNORE_WHITESPACE` | 否 | `true` | 术语匹配时忽略空白，单元格合并后被拆开的词（如 `Star t Dat e`）也能命中术语库 |
| `BABELDOC_KEEP_GLOSSARIES_WITH_AUTO_EXTRACT` | 否 | `true` | 项目里的翻译一律开启自动术语抽取；这个选项让翻译照样按全局术语库和项目术语库执行，原文相同时优先于自动抽取的术语。设为 `false` 时只用自动抽取的术语（BabelDOC 原本的做法），术语库不生效 |
| `BABELDOC_KEEP_PAGE_MARKS` | 否 | `true` | 页眉页脚里的版本号、页码和页眉上的项目方案编号保持原样：不翻译、不重新排版、不抽取为术语。页脚日期照常翻译。设为 `false` 时这些内容会被翻译并重新排版（页码可能变成小字） |
| `MAX_UPLOAD_MB`                 | 否   | `500`                    | 单个上传 PDF 的大小上限（MB）。调大时 Nginx 的 `client_max_body_size` 和公司代理的上限也要一起调                                                             |
| `APP_VERSION`                   | 否   | `CRF Translation V0.0.1` | 页面底部显示的版本号                                                                                                                                         |
| `FILE_RETENTION_DAYS`           | 否   | `30`                     | 上传的 PDF、双语对照 PDF 与纯译文 PDF 的保留天数，超期自动删除。术语快照永久保留                                                                             |
| `DATA_DIR`                      | 否   | `/data`                  | 容器内的数据目录，保持 `/data`，挂载到宿主机的 `/data/translator/data`                                                                                       |
| `BASE_PATH`                     | 否   | 空                       | 应用所在的子路径，这里是 `/translator`，必须和第 8.2 节 Nginx 配置里的 location 一致。为空表示部署在根路径                                                  |
| `ADMIN_EMAILS` | 是 | 空 | 系统管理员的邮箱，多个用英文逗号分隔，不区分大小写。要和他们在 OneLogin 登录后的邮箱一致。只有系统管理员能维护全局术语库、把项目术语移到全局术语库、下载术语快照（ADR 0008）；为空时没有人能做这些操作 |
| `ONELOGIN_USERINFO_URL` | 否 | `http://onelogin:8000/api/userinfo` | OneLogin 的当前用户接口。应用把浏览器带来的 OneLogin 登录 Cookie 转给它，取得员工邮箱 |
| `AUTH_DISABLED` | 否 | `false` | 仅本地开发用：`true` 时不校验身份，所有人都当系统管理员。服务器上保持 `false` |
| `TZ`                            | 否   | 容器默认 UTC             | 容器时区。导出术语库 Excel 时“最后修改时间”按这个时区显示，不设置会比界面时间早 8 小时                                                                       |

注意 `--env-file` 的格式：

- 每行 `KEY=VALUE`，值**不要加引号**，引号会被当作值的一部分（`APP_VERSION` 的值里有空格也不加引号）。
- `#` 开头的行是注释；写在值后面的 `#` 会被当成值的一部分，不要在行尾写注释。

## 7. 启动 MySQL

```bash
docker network create translator

docker run -d --name translator-mysql \
  --network translator \
  --restart unless-stopped \
  --env-file /etc/translator/mysql.env \
  -v /data/translator/mysql:/var/lib/mysql:Z \
  repository-tst.hengrui.com/docker-proxy/library/mysql:8.4 \
  --character-set-server=utf8mb4 --collation-server=utf8mb4_0900_ai_ci
```

- 不加 `-p`，MySQL 只在 Docker 网络 `translator` 内可访问。
- `:Z` 把数据目录的 SELinux 标签改为容器可读写。Oracle Linux 默认开启 SELinux，不加的话 MySQL 可能没有权限写数据目录。

首次启动要初始化数据库，大约需要半分钟。等待它可以接受 TCP 连接：

```bash
until docker exec translator-mysql mysqladmin ping -h 127.0.0.1 --silent; do sleep 2; done; echo "MySQL ready"
```

## 8. 启动应用并接入 Nginx

### 8.1 启动应用

```bash
docker run -d --name translator \
  --network translator \
  --restart unless-stopped \
  --env-file /etc/translator/translator.env \
  -v /data/translator/data:/data:Z \
  translator:20261214

# 加入 OneLogin 的网络，让 onelogin-nginx 能用容器名 translator 访问应用
docker network connect onelogin translator
```

- 不加 `-p`：应用只在 Docker 网络内可访问，外部请求都经过 `onelogin-nginx`。
- 每次重新创建 `translator` 容器（升级、改配置）后，都要再执行一次 `docker network connect onelogin translator`。

容器启动时先执行 `alembic upgrade head` 建表或升级数据库结构，再启动 uvicorn（单 worker）。MySQL 还没就绪时迁移会失败、容器退出，`--restart unless-stopped` 会自动重试。

查看启动日志：

```bash
docker logs -f translator
```

看到 `Application startup complete.`，并且没有报错，说明启动成功。

### 8.2 修改 OneLogin 的 Nginx 配置

把 `deploy/nginx/translator.conf` 里的两个 `location` 复制到 `/etc/onelogin/nginx/default.conf` 的 `server` 块里，放在兜底的 `location /` 之前（和 reportkit 那段并列）：

```nginx
    # ---- CRF 翻译 ----
    location = /translator { return 301 /translator/; }

    location /translator/ {
        set $translator_upstream http://translator:8000;
        proxy_pass $translator_upstream;

        client_max_body_size 600m;
        proxy_request_buffering off;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
    }
```

- `proxy_pass` 的地址只写到端口，末尾不要带 `/` 或其他路径，请求会带着 `/translator` 前缀原样转发。
- `client_max_body_size 600m`：server 级只有 10m，不在这里放宽的话，上传 PDF 会返回 413。
- `proxy_request_buffering off`：大文件直接流式转给应用，不先写到 Nginx 容器的临时目录。

检查语法并重新加载，不中断现有连接：

```bash
docker exec onelogin-nginx nginx -t && docker exec onelogin-nginx nginx -s reload
```

### 8.3 检查

```bash
curl -fsS http://<服务器内网IP>:8001/translator/health   # 经过 Nginx 访问应用，返回 {"status":"ok"}
curl -sI http://<服务器内网IP>:8001/translator            # 301，Location: /translator/
docker ps --filter name=translator                      # translator 的 STATUS 一段时间后显示 (healthy)
docker logs --tail 20 onelogin-nginx                    # 能看到上面的请求，没有 error
```

再从应用容器里确认它能访问 OneLogin 和公司翻译接口：

```bash
docker exec translator python -c "import httpx; print(httpx.get('http://onelogin:8000/api/userinfo').text)"           # {"logged_in":false}
docker exec translator python -c "import httpx; print(httpx.get('https://ai-translate.hengrui.com').status_code)"     # 200
```

## 9. 上线验证

1. 浏览器打开 `https://<门户域名>/translator/`，顶部有“项目”“全局术语库”两个页面，页面底部显示版本号。
2. 不登录 CDSC 应用门户时打开“全局术语库”，没有新增、导入、导出按钮和“操作”列。用 `ADMIN_EMAILS` 里的账号在 `https://<门户域名>/` 登录后刷新页面，按钮出现；新增一条术语，刷新后仍在。`docker logs translator` 里能看到这次新增和操作人邮箱。
3. 导入全局术语库。新部署的环境里术语库是空的：在已有术语的环境（如开发机）打开“全局术语库”点“导出”，再用系统管理员账号在新环境点“导入”，选择导出的文件。中文、英文、适用方向和分类会保留，创建时间和修改时间记为导入时间。和第 2 步新增的术语重复时整批拒绝，先删掉那条。
4. 在“项目”页面新建一个项目，进入后在“翻译任务”标签页上传一个小的 CRF PDF，任务完成后能下载纯译文 PDF、双语对照 PDF 和术语清单，译文里使用了全局术语库中的术语。
5. 上传一个接近 500 MB 的 PDF，确认上传不会返回 413 或中途断开（验证 Nginx 和公司代理的上限，第 2.3 节）。
6. 执行一次第 10.3 节的备份脚本，确认 `/data/translator/backup` 下生成了数据库和术语快照两个备份文件。

## 10. 日常运维

### 10.1 常用命令

```bash
docker ps --filter name=translator             # 容器状态
docker logs -f --tail 200 translator           # 应用日志（翻译任务的进度和报错都在这里）
docker logs --tail 200 translator-mysql        # MySQL 日志
docker stats --no-stream translator            # 内存和 CPU 占用
```

`--env-file` 的内容在创建容器时读取，修改 `translator.env` 后 `docker restart` 不会生效，要删除容器后重新创建：

```bash
docker rm -f translator
# 再执行第 8.1 节的两条命令（docker run 和 docker network connect）
```

重启或重建应用容器会中断正在运行的翻译任务：任务被标记为失败（原因“服务重启中断”），用户需要重新上传。操作前先在各项目的“翻译任务”标签页确认没有运行中和排队中的任务。

服务器重启后，Docker 服务开机自启，两个容器因为 `--restart unless-stopped` 自动启动，`translator` 也会自动重新加入 `onelogin` 网络。

### 10.2 进入 MySQL 命令行

```bash
docker exec -it translator-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot "$MYSQL_DATABASE"'
```

### 10.3 定时备份

`scripts/backup.sh` 每次导出数据库，并打包术语快照目录 `/data/translator/data/snapshots`（每个翻译任务使用的术语，永久保留，不在数据库里）。上传的 PDF 和译文 PDF 30 天后自动删除，不备份。数据库密码取自 MySQL 容器自己的环境变量，脚本里不保存密码。

每天凌晨 3:40 备份到 `/data/translator/backup`，保留 14 天（和 OneLogin 的 3:30 错开）：

```bash
# 确认 cron 服务可用（最小化安装可能没有）
dnf -y install cronie && systemctl enable --now crond

crontab -e
# 加入一行：
40 3 * * * /opt/translator/scripts/backup.sh >> /var/log/translator-backup.log 2>&1
```

手动执行一次验证：`/opt/translator/scripts/backup.sh`。

备份和数据在同一台服务器上，服务器磁盘损坏时会一起丢失。建议定期把 `/data/translator/backup` 复制到其他存储。

### 10.4 从备份恢复

```bash
# 数据库
gunzip -c /data/translator/backup/translator-<时间>.sql.gz | \
  docker exec -i translator-mysql sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot "$MYSQL_DATABASE"'

# 术语快照
tar -xzf /data/translator/backup/translator-snapshots-<时间>.tar.gz -C /data/translator/data
chown -R 10001:10001 /data/translator/data/snapshots

docker restart translator
```

### 10.5 升级

```bash
# 1. 先备份
/opt/translator/scripts/backup.sh

# 2. 上传新代码到 /opt/translator（同第 4 节），构建新标签的镜像
cd /opt/translator
docker build -t translator:<新版本> .

# 3. 在页面上确认没有运行中和排队中的翻译任务，然后删除旧容器，用新镜像重新创建
docker rm -f translator
docker run -d --name translator --network translator --restart unless-stopped \
  --env-file /etc/translator/translator.env -v /data/translator/data:/data:Z translator:<新版本>
docker network connect onelogin translator

# 4. 查看日志，确认数据库迁移和启动成功
docker logs -f translator
```

- 一定要先删除旧容器再启动新容器，不能让新旧两个应用容器同时运行。
- 解压新代码前，先删除 `/opt/translator` 下旧的 `vendor/wheels/*.whl` 和 `deploy/offline-assets/*.zip`，避免新旧文件混在一起（`deploy/offline-assets/` 里只能有一个资源包）。
- 如果 `deploy/nginx/translator.conf` 有改动，把改动合并到 `/etc/onelogin/nginx/default.conf` 里 CRF 翻译那一段，再按第 8.2 节检查并重新加载。

### 10.6 回退

用旧标签的镜像重新创建容器（第 10.5 节第 3 步，换成旧标签）。如果新版本包含数据库结构变更，旧版本可能无法使用新结构，此时先用升级前的备份恢复数据库（第 10.4 节），再启动旧镜像。

旧镜像确认不再需要后，用 `docker image rm translator:<旧版本>` 清理。

## 11. 常见问题

| 现象                                                                  | 可能原因和处理                                                                                                                                                                    |
| --------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 构建时拉取 `repository-tst.hengrui.com/docker-proxy/...` 镜像失败     | 服务器访问不了公司 Harbor，确认第 2.2 节的网络访问                                                                                                                                |
| 构建时 `npm ci` 或 `uv pip install` 超时                              | 服务器访问不了 `nexus.hengrui.com`                                                                                                                                                |
| 构建时 `uv pip install` 报哈希不匹配                                  | Nexus 上的文件和 `uv.lock` 记录的不一致，通常是 Nexus 缓存了损坏的文件。请 Nexus 管理员清除对应包的缓存后重试                                                                    |
| 构建时 `ls: cannot access '/tmp/offline-assets/offline_assets_*.zip'` | 源码包里没有离线资源包（资源包不在 git 仓库里）。按第 3 节生成后重新打包上传                                                                                                     |
| 构建时恢复资源包失败，或 `ls` 列出了多个文件                          | `deploy/offline-assets/` 里有多个或损坏的资源包。只保留一个，必要时在开发机上重新生成                                                                                             |
| MySQL 容器反复重启，日志有 `Permission denied`                        | 数据目录挂载缺少 `:Z`。确认第 7 节命令                                                                                                                                            |
| 应用容器反复重启，日志有 `Can't connect to MySQL server`              | MySQL 还没初始化完成（稍等即可），或 `DATABASE_URL` 主机名不是 `translator-mysql`、应用和 MySQL 不在同一个网络 `translator`                                                       |
| 日志有 `Access denied for user 'translator'`                          | `DATABASE_URL` 中的密码和 `mysql.env` 的 `MYSQL_PASSWORD` 不一致，或密码含特殊字符未做 URL 编码。`mysql.env` 只在数据目录为空的首次启动时生效，之后改它不会修改 MySQL 中的密码 |
| 应用日志有 `PermissionError`，路径在 `/data` 下                       | 宿主机的 `/data/translator/data` 不属于 uid 10001。执行 `chown -R 10001:10001 /data/translator/data`                                                                              |
| `curl http://<服务器内网IP>:8001/translator/health` 返回 502          | Nginx 连不上应用。确认 `translator` 在运行，并且执行过 `docker network connect onelogin translator`（`docker inspect translator` 的 Networks 里要有 `onelogin`）                 |
| 访问 `/translator/` 返回 404，`{"detail":"Not Found"}`                | 应用的 `BASE_PATH` 没有设置成 `/translator`，或 Nginx 的 `proxy_pass` 地址末尾带了路径，前缀被改写                                                                                |
| 访问 `/translator/` 显示的是 OneLogin 的页面                          | Nginx 配置里没有 CRF 翻译那一段，或放在了 `location /` 之后没有生效；改完后要重新加载（第 8.2 节）                                                                                |
| 上传 PDF 返回 413                                                     | Nginx 的 `location /translator/` 里没有 `client_max_body_size 600m`，或公司代理的请求体上限不够（第 2.3 节）。页面提示“文件超过 500 MB 上限”时是应用自己的限制                    |
| 全局术语库页面显示“暂时无法确认身份”                                  | 应用连不上 OneLogin。确认 `onelogin` 容器在运行、`translator` 在 Docker 网络 `onelogin` 里、`ONELOGIN_USERINFO_URL` 正确；应用日志有“向 OneLogin 查询身份失败”                     |
| 系统管理员登录后仍看到“仅系统管理员可以维护”                          | `ADMIN_EMAILS` 里的邮箱和 OneLogin 的登录邮箱不一致，或用了中文逗号分隔。改 `translator.env` 后要重新创建容器（第 10.1 节）                                                       |
| 在另一个环境的门户登录过之后，本环境显示成未登录                      | 两个环境的 OneLogin 都设置了 `COOKIE_DOMAIN=.hengrui.com` 时，登录 Cookie 同名同域，后登录的覆盖先登录的。在本环境的门户重新登录                                                  |
| 翻译任务失败，原因“翻译接口登录失败，请检查账号配置”                  | `HR_TRANSLATE_USERNAME`、`HR_TRANSLATE_PASSWORD`、`HR_TRANSLATE_CAPTCHA_VERIFICATION` 填错，或服务器访问不了 `ai-translate.hengrui.com:443`（连不上时也报这个原因）。按第 8.3 节检查网络，应用日志里有具体错误 |
| 翻译任务失败，原因“翻译接口调用失败”                                  | 翻译接口返回错误或超时，应用日志里有“翻译接口第 N 次调用失败”和具体原因。接口恢复后重新上传                                                                                       |
| 翻译任务失败，原因“无法连接大模型服务”                                | 服务器访问不了 `llmaas.hengrui.com:443`。在服务器上执行 `curl -sI https://llmaas.hengrui.com/v1/models` 检查网络                                                                  |
| 翻译任务失败，原因“大模型服务鉴权失败，请检查 API Key 配置”           | `OPENAI_API_KEY` 不对。改 `translator.env` 后要重新创建容器（第 10.1 节）                                                                                                         |
| 翻译任务失败，原因“翻译进程异常退出”                                  | 多半是内存不够，翻译子进程被系统杀掉。用 `docker stats` 和 `dmesg \| grep -i oom` 确认，增加服务器内存                                                                            |
| 译文里表格的短标签字号变得很小                                        | `BABELDOC_EXPAND_BEFORE_SHRINK` 被设成了 `false`，或装的不是恒瑞 fork 的 babeldoc                                                                                                 |
| 窄列表头译成碎片（中英混杂，如"星 t 数据 e"）                         | `BABELDOC_MERGE_CELL_LINES` 被设成了 `false`，或装的 babeldoc 早于 `0.7.1+hengrui.4`                                                                                              |
