# 发布渠道分离（稳定版 latest 与 main nightly）设计

沿用 [opendataworks#578](https://github.com/opendata-lab/opendataworks/pull/578) 的发布渠道模式，将正式版（`vX.Y.Z`）与 `main` 分支滚动预发布（`nightly`）分离。

## 用例与验收锚点

1. **无 tag 拉取默认稳定镜像**：`docker pull <ns>/<image>` 获取最新稳定版，而非 `main` 构建。
   - 锚点：`main` 推送产出 `:main`（无 `:latest`）；`vX.Y.Z` 标签推送产出 `X.Y.Z`、`X.Y`、`latest`。
2. **GitHub Latest 标记停留在最新稳定版**：无论 `main` 推送多频繁，`Latest` 徽章不离开最新 `v*` 发布。
   - 锚点：`main` 滚动发布使用 `nightly` 标签、`prerelease: true`、`make_latest: 'false'`；`v*` 发布显式设置 `prerelease: false`、`make_latest: 'true'`。
3. **测试人员获取当前 main 构建**：拉取 Docker `:main` 镜像或下载 `nightly` 预发布的离线包。
   - 锚点：`create-nightly-release` 作业以 `IMAGE_TAG=main` 构建 `oda-deployment-nightly.tar.xz` 并发布到 `nightly` 预发布。

## 非目标

- 不新增版本一致性校验 CI 作业；不修改现有 `v*` 标签或 Release。
- 不在工作流中自动删除历史 `latest` Release（合并后人工处理）。
- 不修改 `deploy/docker-compose.yml` 中的 `:latest` 默认值（现已指向最新稳定版）及本地构建的 `oda-sandbox:latest`。

## 变更方案

- `.github/workflows/docker-build.yml`：
  - `docker/metadata-action@v5` 增加 `flavor: latest=auto` 与 `type=semver,pattern={{major}}.{{minor}}`，移除 `main` 分支的 `type=raw,value=latest`。
  - `workflow_dispatch.inputs.version` 默认值改为 `''`，且在任意分支禁止传 `latest`。
  - `create-release` 显式配置 `prerelease: false`、`make_latest: 'true'`。
  - `create-latest-release` 重命名为 `create-nightly-release`（含并发组），使用 `RELEASE_TAG=nightly`、`IMAGE_TAG=main`、`name: DataAgent nightly`、`prerelease: true`、`make_latest: 'false'`，并在正文注明为基于 `main` 的预发布。
- `README.md` 与 `README_en.md`：更新离线包说明并补充「发布渠道 / Release channels」表格。

## 验证

- 运行 `docker run --rm -v "$PWD:/repo" -w /repo rhysd/actionlint:latest .github/workflows/docker-build.yml` 检查工作流语法与 shellcheck。
- 合并到 `main` 后人工核验 Docker `:main` 推送、GitHub `nightly` 预发布以及 `Latest` 标记保持指向最新 `v*` 版本。
- 下次 `v*` 发版时核验 Docker `X.Y.Z` / `X.Y` / `latest` 与 GitHub `Latest` 标记更新。
