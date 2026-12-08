# 通过 pdf2zh_next 调用 BabelDOC

PDF 的解析、翻译和生成由 BabelDOC 完成，但后端不直接调用 BabelDOC，而是调用 pdf2zh_next 的 `high_level.do_translate_async_stream`。BabelDOC 的 README 写明它的 Python API 都是内部接口、不提供支持，官方推荐的程序化入口就是这个函数。它还提供进度、错误、完成三类事件流，可以直接驱动网页上的翻译进度显示，并且支持取消。

## Considered Options

- **子进程调用 `babeldoc` 命令行**：README 说明命令行主要用于调试，不对终端用户提供支持，而且进度只能靠解析日志获得。
- **直接调用 BabelDOC 的 Python 内部 API**：省掉一层依赖，但接口随时可能不兼容地变动。BabelDOC 的版本号规则是以 pdf2zh_next 的兼容性为准的。

## Consequences

pdf2zh_next 和 BabelDOC 的版本都要锁定，一起升级。大模型通过 pdf2zh_next 的 `OpenAICompatible` 引擎接入。
