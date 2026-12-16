# 统一API配置

页面顶部的“统一API配置”打开独立配置窗口，不改变C1至C4原有流程、卡片、规则及执行权限。当前服务中大模型调用默认使用全局连接，支持选模型的任务可单独指定连接：AI流程编排、操作范围判断、参数提取、文档意图识别、原三智能体和C4候选规划测试。离线规则不调用模型；腾讯云语音与MQTT凭据不随之修改。单独运行的其他项目或doc_agent进程不由本服务管理。

## 操作

1. 打开窗口并读取当前配置。原Key不会返回浏览器；同一配置地址不变时留空保留原Key，变更地址必须重新输入，输入新Key则替换。
   API-Key使用普通文本框，不使用密码框，并关闭自动填充和拼写检查；输入的新Key可见，保存或关闭后清空。浏览器或扩展自身的提示仍由其设置决定。
2. 选择“新增模型配置”，填写唯一编号、连接名称、API根地址、模型和Key。地址不包含 `/chat/completions`，但须保留服务商要求的 `/v1` 等路径。
3. 选择请求参数类型，在高级区设置思考模式、温度、超时、输出上限和JSON模式。首次接入建议选择“跟随模型”。
   可在“粘贴JSON快速填入”区粘贴下面的格式，点击解析后检查表单，再测试或保存。导入本身不发送请求、不保存配置；Key空白或省略时不覆盖已有填写，成功后清空JSON，关闭窗口也清空Key及JSON。
4. 可主动点击“测试连接”。它会向填写的地址发送Key和一条短请求，可能计费，但不保存配置；通过仅说明该模型能响应测试JSON，不代表业务任务均已通过。
5. “仅保存配置”可登记备用模型，不切换默认。若编辑的就是当前默认，其修改也会生效。首次配置会成为默认。“保存并设为默认”切换后续请求，无需重启。只能删除备用配置。

仅支持OpenAI兼容的 `chat/completions` 接口。关闭JSON模式表示不发送 `response_format`，并不允许模型返回任意格式。超时、输出上限、JSON模式按配置独立保存；业务自身还会限制请求输出额度。连接失败不自动换Key、换模型或用规则结果冒充成功。

## 请求参数类型

API-Key按不透明凭据处理，不限制`sk-`、`sk-proj-`等前缀或固定长度，只限制1至4096个可打印ASCII字符，不允许内部空白、中文及控制字符。Key只由服务端用于发往用户所选模型地址的Authorization Bearer请求头，不放入模型消息、智能体快照、实验记录或API响应。

| 连接 | API根地址 | 请求参数类型 |
| --- | --- | --- |
| OpenAI | `https://api.openai.com/v1` | `openai`：使用max_completion_tokens，不发送temperature，避免部分推理模型拒绝该参数 |
| 千问百炼 | 按控制台复制同地域OpenAI兼容地址，例如北京旧域名`https://dashscope.aliyuncs.com/compatible-mode/v1`；也支持业务空间专属域名 | `qwen`：指定思考模式时发送 enable_thinking，旧配置未指定时保留关闭行为 |
| DeepSeek | `https://api.deepseek.com` | `deepseek`：指定时发送 thinking.type，仅关闭思考时可发送温度 |
| Kimi | `https://api.moonshot.cn/v1` | `kimi`：指定时发送 thinking.type，不发送温度 |
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm`：指定时发送 thinking.type |
| 其他兼容服务 | 服务商提供的根地址 | `standard`：不发送思考参数 |

“跟随模型”省略思考参数。OpenAI 开启和关闭分别使用 reasoning_effort=medium 和 none。不同型号支持的参数可能不同，参考 [DeepSeek](https://api-docs.deepseek.com/guides/thinking_mode)、[Kimi](https://platform.kimi.com/docs/api/chat)、[GLM](https://docs.bigmodel.cn/cn/guide/capabilities/thinking)、[千问](https://help.aliyun.com/zh/model-studio/deep-thinking)。

使用OpenAI平台API-Key，而不是ChatGPT网页登录凭据；ChatGPT订阅不等于API调用额度。千问须使用百炼API-Key，不是阿里云AccessKey ID/Secret或千问网页登录凭据；Key与地址地域必须一致。只更换Key而不更换地址、模型与请求参数类型，不能切换服务商。

当前没有实现Responses API、DashScope原生接口、流式思考输出或任意自定义请求参数。只支持思考模式或不支持JSON输出的模型不保证适用。连接测试最多使用2048 token，同时受当前配置输出上限限制；即便测试通过，完整任务仍须按业务契约验收，不声称所有模型兼容。

JSON示例（模型名替换为账号实际开通的型号）：

```json
{
  "name": "OpenAI测试",
  "base_url": "https://api.openai.com/v1",
  "api_key": "",
  "model": "填写模型名称",
  "request_style": "openai"
}
```

千问将地址改为控制台提供的同地域地址，request_style改为qwen。允许字段只有name、base_url、api_key、model/default_model、request_style、timeout_seconds、max_tokens、json_mode、thinking（auto/enabled/disabled）、temperature（0至2或null）。更换地址时会清空输入框中的旧Key。请在测试前核对请求类型和地址。

接口依据（2026-12-11查阅）：[OpenAI鉴权](https://developers.openai.com/api/reference/overview)、[Chat Completions参数](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)、[千问OpenAI兼容说明](https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope)、[百炼错误码与思考模式限制](https://help.aliyun.com/zh/model-studio/error-code/)。这些是接入依据，不是实验方法知识批准。

## 初始配置和迁移

没有保存配置时，按以下优先级选择**一组完整连接**，不是每个模块各取自己的Key：

1. `DEEPSEEK_API_KEY` 及其地址、模型。
2. 没有前者时，使用 `AGENT_HARNESS_API_KEY` 及其地址和已登记模型。
3. 再无前者时，使用 `DOCUMENT_INTENT_API_KEY`，最后使用 `DASHSCOPE_API_KEY`。

旧的智能体模型白名单作为初始模型选项；默认模型仍须登记。已保存的统一配置优先于全部旧模块配置；旧文件不会被程序改写。文档模块不再独立读取专属模型覆盖项。统一配置损坏或无法解密时明确报错，不静默回退到旧Key。

一条HTTP请求会固定一份连接快照，因此同一编排中的多次模型调用不会中途切换。两套智能体在提交时固定网关、模型和Key，排队后也保持原配置。记录只保存连接名称、配置修订号、模型参数和调用指标，不保存Key；历史记录不因切换而改写。

## 密钥保存和部署

- 默认文件位于智能体历史目录旁的 `llm-settings.json`，随现有持久卷保存，并被Git和镜像构建上下文排除。可通过服务端 `LLM_CONFIG_PATH` 改位置；外置路径也应限制权限、排除版本管理。
- 根据测试阶段要求，多模型配置采用`server-file-v2`，兼容读取`server-file-v1`；两者均为普通JSON文件，包含明文Key，不再绑定Windows账号，也不需要加密主密钥，Windows和Linux行为一致。
- 原Key不会通过配置读取、智能体记录或页面资源接口返回。手动填写/粘贴时浏览器必然暂时持有输入的新Key，请只在可信设备使用配置窗口；保存或关闭后清空敏感输入，不使用浏览器localStorage/sessionStorage。
- 这是测试便利与磁盘保密之间的明确取舍，不是加密存储。拥有服务器文件读取权限的用户可读Key；限制目录/文件权限，不共享数据目录、打包文件、备份或配置文件。默认路径被Git及镜像上下文排除，外置路径同样需要自行排除。
- 旧DPAPI/Fernet文件只兼容读取，显式点击保存才迁移为普通文件；读取本身不自动降低保护。旧文件仍需原账号/原主密钥才能解密；无法解密时不静默绕过，可由部署者移走旧配置并重新填写，不自动删除。cryptography依赖仅保留用于读取旧Fernet文件。
- 保存采用临时文件、原子替换和配置修订检查，避免部分写入或其他窗口覆盖新版本。新配置验证或保存失败时不替换旧配置。服务按现有单进程方式运行。

旧Fernet格式依据：[cryptography官方文档](https://cryptography.io/en/latest/fernet/)。正式部署如需磁盘保密，应另行配置密钥管理，不把本测试模式当作生产安全方案。

## 管理权限和网络边界

默认只允许真正的回环客户端通过 `localhost`、`127.0.0.1` 或 `::1` 管理配置，不能仅伪造转发头取得本机权限。配置API要求专用请求头，拒绝跨站Origin。

远程管理必须同时具备：

- 服务端设置随机的 `LLM_CONFIG_ADMIN_TOKEN`，至少24字符。设置后本机管理同样需要口令。口令只用于配置管理，不是模型API-Key；界面关闭后清空，不写浏览器存储。
- HTTPS连接。TLS在反向代理结束且后端关闭代理头时，管理员还需用 `LLM_CONFIG_TRUSTED_PROXIES` 明确登记可信代理的IP或CIDR；只有这些代理的 `X-Forwarded-Proto: https` 被认可。不要配置不必要的宽网段。
- 原有受限访问入口继续保留，不应把整个应用公开给任意用户。统一配置的额外权限不代替部署访问控制。

模型地址默认仅允许HTTPS，不接受账号、密码、查询参数或片段；持久配置的模型调用前核对DNS结果，阻止非公网目标，不跟随重定向。只有服务端显式开启 `LLM_CONFIG_ALLOW_LOCAL_MODEL=true`（或已有本机模型测试开关）时，才允许回环模型地址。该开关不允许任意内网主机；它不影响配置管理接口的认证。

## 接口

- `GET /api/llm-config`：脱敏的当前连接、模型列表、修订号及保存说明，永不返回Key。
- `PUT /api/llm-config`：验证并保存到服务端普通文件；Key留空保持。提交 `expected_revision` 防止旧窗口覆盖新配置。
- `POST /api/llm-config/test`：只测试本次提交的候选配置，不保存。

三项均要求 `X-LLM-Config-Request: 1`；需要管理员口令时，通过 `X-LLM-Config-Admin` 提交。按编号保存时提交 `profile_id`、`action`（save/activate/remove）、`name`、`base_url`、`profile`、`api_key`、`expected_revision`。最多12个命名配置，`default` 为当前默认配置的别名。多模型文件不接受旧版整表覆盖。

测试包含无需主密钥的保存与读取、旧密文迁移、错误地址、访问权限、长Key和未知前缀、OpenAI/千问请求体差异、模型切换、HTTP请求快照及排队网关快照；本机假模型和Chrome验证JSON填入、四条调用链与原流程不变。未据此声称真实服务商调用已验证、专业方法正确、Linux容器已实机部署或硬件可执行。
