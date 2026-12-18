# 支持与验证矩阵

Steam DLC 的宿主下限为 AstrBot 4.29.0。该版本请搭配游戏连结 Core ≥0.2.12，早期的 Core 0.2.8–0.2.11 要求 AstrBot ≥4.29.1。完整 Git 克隆安装需 Core ≥0.2.13，旧版 Core 请使用发行 ZIP。建议先启用 Core，再启用 DLC。

宿主下限依据插件入口使用的注册、加载事件和插件查询接口，以及 Core 管理页的接口要求。版本声明用于安装检查，具体环境的运行验证范围以对应版本的记录为准。

| 类别 | 能力/环境 | 证据边界 |
| --- | --- | --- |
| 历史 CI | DLC `alpha.7` 自动化 | 仅适用于对应历史源码和工作流；不证明 `beta.1`、真实平台或 Host。 |
| 历史现场来源检查 | beta.1 时原 Host 保存的 Steam Key 完成真实只读完整库刷新；已有 Perfect 授权完成资料查询 | 历史记录只证明对应版本与当时来源；beta.2 的凭据状态预检不等于本轮下游业务已通过。秘密、账号和响应数据不公开。 |
| 隔离/合成 | 单元测试、去标识 fixture、合成双插件 harness、页面视口模拟 | 仅证明相应离线/隔离路径。它们不证明真实新比赛、IM、二维码、真实手机或线上 API。候选测试结果见对应版本的验证记录。 |
| 模型工具模式 | Host `full` / 原生 `skills_like` | 主请求按当前 Host event 和权限生成聚合 `FunctionTool`，完整选择保留全部获准 action；legacy 子集只含对应 action。Host handoff 的 `tools=None` 或显式新 parent 路径沿用原生 full 对象。两者复用逐 action 旧权限、inactive、owner 与 epoch 检查；skills_like 参数阶段仍保留 action 用途。合法真实 Context/event 的直接 Python 调用沿用 Host 基线，SDK 伪造不获权。实际候选需分别验证，源码声明或 schema 快照不等于真实模型成功。 |
| 未验 | 5E 真实查询及头像 | 未提供 5E Token/domain；保持实验性/未验。不得推测图床或把缺少凭据写成空数据成功。 |
| 未验 | Dota 真实 IM 投递和自然新比赛 | 没有受信目标、允许发送条数、时间窗和消息授权，本轮测试出站数为 0。管理页或合成事件不替代真实会话身份。 |
| 未验 | 非空 CS2/Deadlock 样本、真实手机、OS 重启、生产磁盘恢复 | 外部条件未提供或未执行；390px 视口模拟不代表真实手机，备份校验不代表生产磁盘恢复。 |
| 来源限制 | Steam 私密库、OpenDota 收录范围、完美/官匹/5E摘要、Deadlock 社区数据 | 受上游可见性、收录和凭据限制；官匹是完美收录口径，官匹/5E近期摘要不等于完整历史或完整单场。可选 OpenDota Key 不扩大 RPH。 |
| 历史部署验证 | Core 动态页面资源 | PR17 的 Core 0.1.12 候选（`fd713227c00094974c82df969e7883880cbbc8b3`）验证过 LAN HTTP 环境的摘要校验回退、localhost 原生校验、页面和图标。Core 0.1.13 当时只更新元数据并构建。此行仅记录该批历史结果。 |
| Core 既有限制 | `CORE-K01` | 队列整批候选无法入场后，后续 queued 作业可能没有新唤醒；queued 仅查询或取消，不提示 retry。 |
| Core 既有限制 | `CORE-K02` | 同群同模块/类型/来源累计 101 条 active PUBLIC 订阅可能超过投影 100 上限，影响共享 observation 的其他目标。 |

可上传正式插件 ZIP，或从包含根发行清单的 GitHub 仓库链接安装；市场收录后可使用同一组运行文件。Core 0.2.8 的普通包加载会拒绝清单外文件，应使用 GitHub 导出归档或版本附件。Core 0.2.13 的普通包支持含开发文件的工作树。v0.3.4 是首个随 GitHub 源码归档提供根发行清单的正式版本。安装 v0.3.3 或更早版本时，请使用对应版本附件。更新前请备份配置、数据库和现有密钥。回退前应核对目标版本与当前数据库的兼容性，保护最近的配置和数据。普通安装无需额外批准。

## 查阅验证结果

请在对应版本的发布说明和 CI 中查看使用的 AstrBot、Python、操作系统及验证结果。未列出可查证结果的项目仍按未验处理。

GitHub Actions 只在新建并推送正式版本标签（如 `v0.3.4`）时运行。单个 Ubuntu 作业检查标签与发行版本、可安装源码归档和普通 ZIP 的可重复构建，并上传包含插件 ZIP 和 `SHA256SUMS` 的 `complete-dlc-candidate`。

同一作业稀疏检出 [Core 0.2.8 的合并提交](https://github.com/yomihime/astrbot_plugin_yomihime_game_link/commit/de1c0f4636d43a404dcc94a8dd8553fd2a2a4cb6)，用最低支持版本的源码离线验证清单、来源策略和模块工厂，并模拟 DLC 先于 Core 启动的场景。实际 AstrBot 安装与运行需另行验证。

完整离线回归在本地运行。参照 README 的构建命令执行 Python 全量测试、Ruff、mypy 和页面测试，并用 `npm ci --prefix <Core目录>/pages/frontend --ignore-scripts` 安装匹配 Core 的前端开发依赖。页面发布前运行 `node scripts/build_pages.mjs --core-root=<Core目录> --check` 和 `python scripts/sync_page_resources.py --check`。

[历史 v0.2.0-beta.4 发布记录](https://github.com/yomihime/astrbot_plugin_yomihime_game_link_steam_dlc/releases/tag/v0.2.0-beta.4)对应旧版 Core 0.1.13 与 SDK a24 的安装方案。历史 beta.2 使用 a22。相关记录适用于各自版本。
