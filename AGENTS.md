# 项目开发约定（Codex 代理必读）

本文件是本仓库的持久化约定，对当前会话以及以后该项目下所有新会话（含子代理）生效。

## 1. 推送到远程必须先经用户明确许可
- 默认**不要**执行 `git push`（或任何把代码推送到远程仓库的操作）。
- 只有用户明确说「推送 / 提交到远程 / 上传 / push」等指令时，才可推送。
- 本地 `git commit` 可以做，用来记录改动；但推送（push）必须先得到用户确认。
- 该规则对本项目所有会话**永久生效**，不要因为换了会话就自动推送。

## 2. 版本号规则
- 遵循 SemVer：`主版本.次版本.修订号`（如 `0.1.0`）。
- 仅在有实质变更（新增功能 / 修复）且用户要求或准备发版时才递增版本号，按语义递增：
  - 破坏性改动 / 大版本 → 主版本 +1；
  - 新增功能（向后兼容）→ 次版本 +1；
  - 纯修复 / 文档 → 修订号 +1。
- 发版时同步更新 `custom_components/jomoo_zs860_ble/manifest.json` 的 `version`，
  并打对应 tag `vX.Y.Z`。GitHub Release 由 workflow 在推送 tag 时自动生成。

## 3. 每次推送到远程时重新打包并更新版本号
- 每次 `git push` 到远程时，同步执行：更新 `custom_components/jomoo_zs860_ble/manifest.json`
  的 `version`（按第 2 节 SemVer 递增），并重新运行 `scripts/build_zip.py` 打包一次。
- 用 `scripts/build_zip.py` 生成压缩包（等价命令见脚本注释）。
  - 压缩包顶层结构为 `custom_components/jomoo_zs860_ble/`，解压到 HA 配置根目录 `/config` 即用。
  - 自动排除 `__pycache__`、`*.pyc`、`.DS_Store` 等无关文件。
- 产物文件名：`jomoo_zs860_ble-<version>.zip`（version 取自 manifest.json）。
- 产物位置：项目上层目录 `/Users/l/Documents/`（**不要**放在项目目录内）。
- 压缩包**不要**提交 / 推送到远程（产物在项目目录之外，天然不入库）。

## 4. Release 规则
- Release 按版本号生成，**仅当版本号更新时**才生成新的。
- 由 `.github/workflows/release.yaml` 在推送 `v*` tag 时自动构建 zip 并创建 GitHub Release；
  tag 必须与 manifest.json 的 `version` 一致，否则 workflow 会失败。
- 不要手动重复创建同版本号的 Release，也不要为空提交创建 Release。

## 5. 其他约定
- 保留原作者 / 原项目声明：本项目基于 `sxz799/jomoo_sq9650_ble`（更早 `caokang1997/JMGatt_client`），
  任何文档、提交、Release 说明都不得删除或弱化原作者与原项目声明。
- `OUTPUT/`（反编译源码）与各 `*.md` 文档需保留，不得忽略或删除。
- 不要删除 `README_SQ9650.md`（原项目描述文档）。
