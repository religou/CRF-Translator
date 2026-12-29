# PDF 术语翻译

在项目（一个临床研究）里上传 PDF，按全局术语库和该项目的项目术语库在中英文之间翻译，保留原排版，输出双语对照 PDF 和纯译文 PDF。PDF 解析与生成使用 [BabelDOC](https://github.com/funstory-ai/BabelDOC)（通过 pdf2zh_next 调用，见 `docs/adr/0001-通过-pdf2zh-next-调用-babeldoc.md`；用的是恒瑞 fork，wheel 在 `vendor/wheels/`，见 `docs/adr/0002-使用恒瑞-babeldoc-fork.md`），大模型使用公司的 OpenAI 兼容网关。

项目、全局术语库、项目术语库、术语、适用方向、术语分类、术语来源、自动抽取术语、术语快照、翻译方向、翻译任务、双语对照 PDF、纯译文 PDF 等名词的定义见 [GLOSSARY.md](GLOSSARY.md)。

技术栈：FastAPI + SQLAlchemy 2.0 + Alembic + MySQL 8（后端），React 19 + TypeScript + Ant Design 6（前端，构建后由后端在 8000 端口提供）。

## 本地开发

### 环境要求

- Python 3.12。不能用 3.14：pdf2zh-next 2.10.2 与 babeldoc 0.7.1 只支持 `>=3.10,<3.14`。
- [uv](https://docs.astral.sh/uv/)（会按 `.python-version` 使用 3.12）
- Node.js 24 与 npm
- MySQL 8，事先建好库 `translator`（字符集 utf8mb4）

### 步骤

在仓库根目录执行：

```sh
cp .env.example .env          # 然后填写 DATABASE_URL、OPENAI_API_KEY 等
uv sync
uv run babeldoc --warmup      # 首次运行，下载 BabelDOC 模型与字体
uv run alembic upgrade head
npm --prefix frontend ci
npm --prefix frontend run build
uv run uvicorn backend.main:create_app --factory --port 8000
```

打开 http://127.0.0.1:8000/ 访问。`.env` 含密钥，不要提交；临时改配置可以用同名环境变量覆盖（环境变量优先于 `.env`）。

本地开发没有 OneLogin，认不出身份，全局术语库只能查看。要维护它，在 `.env` 里设 `AUTH_DISABLED=true`（见 `docs/adr/0008-全局术语库只有系统管理员能维护.md`）。

前端开发时另开一个终端运行 `npm --prefix frontend run dev`，Vite 开发服务器会把 `/api` 代理到 8000 端口的后端。

### 测试

```sh
uv run pytest -q
```

自动化测试使用临时 SQLite 库，不连接 MySQL，也不调用大模型。端到端验收脚本（需要服务已启动、能访问大模型网关）：

```sh
uv run python scripts/e2e_smoke.py --pdf <文件.pdf> --direction en2zh --project SHR-E2E --out data/e2e/out.pdf --expect 知情同意签署日期
uv run python scripts/compare_dual_pdfs.py --a <双语对照 PDF A> --b <双语对照 PDF B> --report <报告.md>
```

## 部署

部署在 OneLogin 所在的服务器上，用 Docker 单容器运行，通过 `https://onelogin.hengrui.com/translator/` 访问，见 [deploy/deploy.md](deploy/deploy.md)。

本地开发时应用在根路径下运行（`BASE_PATH` 留空）。前端用相对路径引用资源、从页面地址推出接口前缀，同一份构建产物在根路径和子路径下都能用。
