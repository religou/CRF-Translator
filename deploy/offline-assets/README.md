# BabelDOC 离线资源包

构建镜像时，`Dockerfile` 从这个目录恢复 BabelDOC 的版面模型、字体、CMap 和 tiktoken 编码文件，服务器不需要访问外网。

资源包约 200 MB，不进 git 仓库（`.gitignore` 忽略了这里的 `*.zip`）。部署前在开发机上生成：

```powershell
uv run babeldoc --warmup
Remove-Item deploy\offline-assets\*.zip -ErrorAction SilentlyContinue
uv run babeldoc --generate-offline-assets deploy\offline-assets
```

目录里只能有一个 `offline_assets_<哈希>.zip`。详见 `deploy/deploy.md` 第 3 节。
