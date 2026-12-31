# CHANGELOG

本文件只记录**对外契约**的变更（HTTP API 的状态码 / 响应体语义、推送
语义、持久化格式）。实现细节与内部重构不在此列——那些看 git 历史。

版本号：git tag `v<major>.<minor>.<patch>` → 镜像 tag `<major>.<minor>.<patch>`
与 `<major>.<minor>`（**无 `v` 前缀**，见 `DEPLOY.md`）。

---

## [Unreleased]

### Added

- **新增 WebDAV 存储源类型（数据同步上传目标）**（向后兼容增量）：
  - `drivers.type = "webdav"`：实现 `UploadDriver` + `CloudDriver` 读协议（`app/adapters/drivers/webdav.py`），`UPLOADABLE_DRIVER_TYPES` 加入 `"webdav"`，`GET /api/upload-tasks/capabilities` 的 `uploadable_types` 随之包含它；数据同步的目标目录浏览 / 新建目录 / 上传 / 覆盖（保留大的）/ 删除走既有 `UploadDriver` 流程，前端下拉零改动。
  - 新增端点 `PUT /api/drivers/{driver_id}/credential/webdav`（body `{url, username, password}`）：先 `PROPFIND Depth:0` 测连（401 / 不可达 → 400），通过后以 `wdcipher:v2:` 加密落库；非 webdav 类型 → 400。响应 `{"ok": true}`。
  - 新凭据格式 `wdcipher:v2:`（与 `gypcipher` 同一 AES-128-CBC + HMAC 原语）；解绑由 `driver_factory` 的 webdav 解码器负责。
  - **不支持**：测连（`PROBEABLE_DRIVER_TYPES` 不含 webdav）、Token 续期、聚合组、迁移、302 直链播放（WebDAV 直链需 Basic 认证，浏览器重定向不带）。回滚旧镜像：`drivers` 表 webdav 行保留无害，旧代码不知该类型（上传任务校验会拒绝），删除即可。

- **站点每日上传/下载量变化趋势统计**（向后兼容增量，无破坏面）：
  - 新增表 `site_user_data_daily`（`app/db/models.py:SiteUserDataDaily`）：按北京时间自然日记录每站每日首次与最近一次累计上传/下载量快照；删除站点时同事务级联清理；启动时自动从 `site_user_data` 幂等回填当日基线。
  - 新增端点 `GET /api/v1/user-data/daily-stats?days=30&site_id=...`：返回统计窗口内的连续日期序列、全站汇总指标（周期/今日上传下载增量、当前累计总量）及各站每日增量/累计总量数据点。`days` 限制 `1..365`；指定不存在的 `site_id` 返回 **404**；既有 `GET /api/v1/user-data/trends` 保持不变。
  - 面板：辅种域新增「流量趋势」（`/site-stats`）页面，基于 ECharts 提供每日增量 / 累计总量切换、全站汇总 / 分站对比视图及每日明细表。
  - **发布 / 回滚（Rollout & Rollback）**：无开关，随镜像一次性生效。升级后首次启动即在 `DbBootstrap.create_all` 早期自动建表并执行 `backfill_site_user_data_daily()`——按 `(site_id, stat_date)` 幂等可重入、跳过已有行、不覆盖存量，不锁表、不停机、无需人工脚本。回滚旧镜像时该表与回填数据保留无害（旧代码不读取）；确需清理须先导出留档再 `DROP TABLE site_user_data_daily;`（会丢失每日历史，且下次启动会按当次 `site_user_data` 快照重新回填当日基线）。

- **存储源 Token 定时自动续期**（向后兼容增量，无破坏面）：
  - 新增定时作业 `refresh_driver_tokens`（「存储源自动续期」，默认 cron `13,43 * * * *`）：每 30 分钟检查所有启用且已配置凭据的存储源，仅临期时刷新并写回；未临期不发请求，单源失败不影响其它存储源，逐源结果进入作业历史。
  - 既有业务调用时的按需续期与 401 强制刷新重试保持不变。作业启停与 cron 沿用 `/api/v1/scheduler` 既有配置语义，无新增端点、无数据库迁移；回滚旧镜像后该作业消失，存储源恢复为仅按需续期。

- **数据同步配置支持新建云端目录**（向后兼容增量，无破坏面）：
  - 新增端点 `POST /api/upload-tasks/targets`：在目标网盘目录下**新建一层**
    子目录。请求 `{driver_id, parent_id, name}`（`parent_id` 留空 = 账号根
    目录）→ 响应 `{driver_id, parent_id, dir: {id, name}, created}`。
    **同名已存在时 `created=false` 并返回已有目录 id**——不会生成
    `xxx(1)` 副本。
  - `name` 只允许一层（不能含 `/`、`\`，不能是 `.` / `..`，长度 ≤ 128，
    提交前 `trim`）；非法名字 / 不支持上传的存储源 / 上游失败 → **400**，
    存储源不存在 → **404**。鉴权与其它上传任务端点一致（session）。
  - 面板：**「指定存储源」的云端目标目录**与**「网盘聚合」的目标子目录
    选择器**新增「新建目录」入口；本地监听目录与其它目录浏览位置不变。
    新建成功后自动进入该目录（「指定存储源」同时选中；聚合子目录仍需点
    「使用此目录」确认）。

### Removed (BREAKING CHANGE)

- **下线「迁移」（光鸭 → 光鸭手动搬家）功能与页面**
  （受影响调用方：调用 `/api/migrations/*` 的外部脚本、依赖 `resume_paused_migrations` 的运维巡检、收藏 `/migrations` 书签的用户；迁移步骤见本节末）：
  - 移除后端端点 `/api/migrations/*`（`sources` / `targets` / `run` / `jobs` / `cancel` / `resume`）及服务模块 `migration.py`、`migration_jobs.py`、`migration_link_cache.py`；
  - 移除定时作业 `resume_paused_migrations`（迁移额度续传）及 `MigrationPausedJob` ORM 模型（既有 `migration_paused_jobs` 表保留无害，不破坏回滚）；
  - 移除前端「迁移」（`/migrations`）页面与侧边栏入口；
  - 共享底层 `app/services/migration_pipeline.py` 保留供「网盘聚合」继续复用；日常多账号缓冲归拢统一走「网盘聚合」（`/aggregate`）。
  - **迁移步骤（升级镜像前完成）**：① 外部脚本改走「网盘聚合」的 `/aggregate` 接口；② 一次性存量搬家改用 `scripts/fetch_guangya_links.py` + `scripts/submit_guangya_links.py`（本版本已修复其导入，可直接运行）；③ 删除依赖 `resume_paused_migrations` 的巡检/告警项；④ `/migrations` 书签失效属预期，改用「整理与刮削」页。

### 持久化变更

- **`organize_history` 判重键由 `source_path` 扩为 `(source_path, target_path)`**
  （多任务整理的前置修正）：同一源目录可整理到多个目标库，旧单列唯一约束
  让第二个目标库的历史写不进去／覆盖前一条，导致每轮重复整理。SQLite 无法
  `ALTER` 掉 UNIQUE，启动时 `DbBootstrap` 会把旧表改名为
  `organize_history_old_dedupe` → `create_all` 建新表 → `INSERT OR IGNORE`
  搬回全部行 → 删除暂存表。**数据不丢、无停机**；中途崩溃后下次启动自动续跑
  （暂存表已存在时直接进入搬运阶段）。
  **上线与回滚**：
  1. **升级前备份**数据库文件（`data/*.db`）——这是唯一需要提前做的动作；
  2. 搬运在启动时**自动执行**，无开关、不依赖手工脚本；搬运行数与暂存表不一致时
     保留暂存表并打 `organize_history 判重键扩展未完成` 警告，下次启动重试；
  3. **回滚到旧镜像前先去重**：新键允许同一 `source_path` 有多行，旧代码按单列
     `scalar_one_or_none()` 取值，超过一行会抛 `MultipleResultsFound` 让整理任务
     整体失败：

     ```sql
     DELETE FROM organize_history
     WHERE id NOT IN (SELECT MAX(id) FROM organize_history GROUP BY source_path);
     ```

     或直接清空该表——旧判重语义下重跑一次整理即可，代价只是重复整理；
  4. 旧镜像启动后若发现残留暂存表 `organize_history_old_dedupe`，确认数据已搬完
     再手工 `DROP TABLE`；若搬运反复失败，**还原备份 + 旧镜像启动**即可回退。

### Versioning & Deprecation

- **语义化版本影响：major**——移除了公开端点 `/api/migrations/*` 与定时作业 `resume_paused_migrations`。
- **弃用时间线：无兼容期**——旧端点自本次发布起立即 404，调用方须在升级镜像前完成上述迁移步骤；端点与作业名的行为对照见 [3.0.0] 的「旧作业名的端点行为」与 [2.0.0] 的状态码语义说明。

## [3.1.0] - 2026-11-26

### Added

- **免费种推送与监测护栏及可观测性**（向后兼容增量）：
  - 新增运行时参数 `monitor_max_actions_per_run`（默认 `5`，`0` = 不限）：限制单轮异常/停滞清理上限（不影响临期窗口止损），防止网络抖动引发批量误清。
  - 新增只读端点 `GET /api/v1/scheduler/free-seed-status`：返回免费种在途水位、推送冷却、上轮清理分布与当前熔断站点（纯内存 + 轻量查表，不打下载器网络）。
  - `GET /api/v1/sites`（`SiteOut`）新增 `breaker_until` 与 `breaker_open` 字段，透出站点 403/429 熔断状态。
  - `/metrics` 接通并新增 `seedhelper_free_seed_active`、`seedhelper_free_seed_max_active`、`seedhelper_free_seed_outcomes_total`、`seedhelper_cleanup_actions_total`、`seedhelper_sites_breaker_open`、`seedhelper_site_breaker_open`。

### 持久化变更

- **新增表 `migration_paused_jobs`**（`app/db/models.py:MigrationPausedJob`）：
  保存因云添加额度耗尽而**暂停**的迁移任务参数（`id` / `params_json` /
  `paused_at` 索引 / `resumed_by` / `created_at`），是「次日自动续传」
  跨重启的唯一依据。续传成功后该行即被删除，表内只留**暂停且未续传**的任务。
  - **建表方式与时机**：`DbBootstrap.create_all` 在启动早期执行
    `Base.metadata.create_all`——纯**新建表**（不是对存量表 ALTER），
    不触碰既有表，无锁表 / 停机需求；`paused_at` 索引随建表一次性创建，
    无在线索引步骤。
  - **降级可见**：落库失败会打
    `暂停迁移任务落库失败（降级为仅内存续传）` 的 WARNING
    （`app.services.migration_jobs._persist_paused`），功能退化为仅进程内
    续传，不影响迁移任务本身。
  - **回滚**：首选回退镜像——旧代码不读该表，列 / 表留着无害。确需删表执行
    `DROP TABLE migration_paused_jobs;`，会一并丢掉尚未续传任务的参数：
    删表前先 `SELECT id, params_json, paused_at FROM migration_paused_jobs;`
    留档，回滚后按原参数人工重跑这些迁移。

### Versioning & Deprecation

- **语义化版本影响：minor**（本次发布 `v3.1.0`，镜像 tag `3.1.0` / `3.1`）
  ——本次仅**新增**只读端点 `GET /api/v1/scheduler/free-seed-status`、
  `SiteOut` 的 `breaker_until` / `breaker_open` 字段与新的 Prometheus 指标，
  并新增运行时参数 `monitor_max_actions_per_run`（默认 `5`，改成 `0`
  即恢复旧行为「不限单轮清理」）。旧客户端忽略未知字段即可，无删除 /
  改名，无破坏面。
- **弃用项：无。** 本次不弃用任何端点、字段或作业名；后续若有替代
  计划，会在此处补充弃用时间线与迁移步骤。

## [3.0.0] - 2026-11-22

### Removed（BREAKING，major：v3.0.0）

- **115 网盘支持整体移除**——媒体库域现在只支持光鸭盘。

  **删除的端点**（调用方会拿到 404）：

  - `GET /api/drivers/device-types`（115 设备类型清单）
  - `POST /api/drivers/{id}/incremental` 与
    `POST /api/drivers/{id}/incremental/baseline`（基于 115 生活事件流的
    增量同步）
  - `GET /api/incremental-jobs/{id}`（增量任务进度）
  - `GET /api/drivers/{id}/diag/{remote_id}`（115 直链参数诊断）

  **响应体字段删除**：`GET/POST/PATCH /api/drivers*` 不再返回 / 接受
  `device_type`；`POST /api/drivers` 的 `device_type` 字段现在会被
  `extra="forbid"` 拒绝（400）。

  **迁移端点语义收窄**：`POST /api/migrations/run` 与
  `GET /api/migrations/sources` 的**源必须是光鸭盘**；115 源返回 400。
  `submit_interval_sec` 上限从「按源类型 60s/5s」统一为 **5s**。

  **持久化变更**：`drivers.device_type` **不再被 ORM 映射**（读 / 写都
  不再经过它），但**表中的列会保留**——本次没有对应的 `DROP COLUMN`
  迁移（列留着对旧代码同样无害，反而让**回滚旧镜像不需要加回该列**）。
  `link_cache` 的 UA 分桶保留（对绑定 UA 的驱动仍是正确性要求）。

  **迁移步骤**：① 删掉脚本里对上述端点的调用（增量同步改用全量扫描
  `POST /api/drivers/{id}/scan`，它是幂等的）；② 115 存储源行会保留但
  不可用（驱动类型未注册）——确需清理请手工删除对应行与磁盘上的 strm，
  没有自动清理（避免误删）；③ 依赖 `device_type` 的调用方改为不传。

### Added

- **`GET /api/v1/scheduler` 新增业务域分栏字段**（纯新增，向后兼容）：
  - `jobs[]` 增 `module`（`seed` / `media`，作业所属业务模块）与
    `module_title`（页面展示名，如「辅种域」）；
  - 顶层增 `modules: [{key, title, job_count}]`（顺序 = 作业注册顺序，
    即页面上的分组顺序）。

  用途：面板「定时任务」页按业务域分成「辅种」「媒体库」两栏展示，
  不再混排成一张清单。`module_title` 与侧栏一级菜单同名（辅种 / 媒体库）。
  旧客户端忽略未知字段即可。

- **`GET /api/v1/scheduler` 新增数据流依赖字段**（纯新增，向后兼容）：
  `jobs[]` 增 `depends_on`（上游作业名，无依赖为 `null`）与
  `min_trigger_interval_sec`（依赖触发门槛）。用途：面板画「上游 → 下游」
  链路并标注触发条件。旧客户端忽略未知字段即可。

### Removed

- **移除 `refresh_user_data` 独立周期作业**（原 `*/30 * * * *`），其职责**并入
  `fetch_all_sites`**（见下一条 Changed）：

  `POST /scheduler/refresh_user_data/…` 调用方需改用 `fetch_all_sites`
  （`toggle` / `cron` / `config` 返 404；`run` 返 200 + `ok=false`——端点对照表
  见下方「Versioning & Deprecation」）。作业数 10 → 9。

### Changed

- **站点信息获取并入「站点拉取」作业**（`fetch_all_sites`）：

  两者本来就遍历**同一批启用站点**，合并后共用一条 cron 心跳（`*/10`）：

  1. 站点拉取 → 种子列表写 `torrent_index`（推送的候选来源）
  2. 站点信息获取 → 上传/下载/做种/时魔写 `site_user_data`（选种排序的输入）

  **行为影响**：

  - 用户数据新鲜度从「30 分钟」提升到 **10 分钟**——`push_and_monitor_free`
    的时魔封顶档排序跟着变准
  - 站点请求量：每站每轮多 1 次 `/mybonus.php`（9 站 × 6 轮/小时 ≈ 54 次/小时，
    原独立作业是 18 次/小时）。若需压回旧量级，在作业内给后半段加个时间门槛
    即可（`job_compose` 已支持段级跳过）
  - 作业历史里该作业现在有两步：`站点拉取` / `站点信息获取`（各自带逐站明细）
  - **两段各自容错**：一段抛错不影响另一段；返回的顶层字段
    （`total_written` / `scanned_sites`…）保持不变，用户数据结果另挂 `user_data` 键
  - 面板「站点」页打开时仍会自动测连并顺手刷新（`POST /sites/test-all` +
    `/user-data/refresh`，5 分钟冷却）——现在它是「额外的一次即时刷新」，
    不再是唯一的刷新时机

- **面板菜单拆分「设置」**：`/settings` 原为「调度作业 + 环境变量」两个
  tab，现拆成两个平级菜单——`/scheduler`（定时任务，辅种 / 媒体库分栏）与
  `/settings`（设置 · 环境变量），并移入新的「系统」一级菜单。
  两者都是 SPA 深链接，刷新仍回退到 `index.html`（无 HTTP 契约变化）。

- **免费种推送与免费窗口监测合并为一个作业**（`push_and_monitor_free`）：

  - 原两个作业 `push_free_torrents`（推送）与 `monitor_free_window`
    （监测）合并；cron 统一为 **10 分钟心跳**（监测要求），推送由作业
    **内部节流到 ≥30 分钟一次**（站点限频决定，与合并前频率一致）。
  - **面板变化**：「定时任务 → 辅种」少一个作业卡片，配置弹框里两个作业的
    运行参数（推送 + 监测共 5 项）合并到同一个弹框。
  - **配置迁移**（启动期自动执行）：`scheduler_job_settings` 里两条旧行合并为
    一条，**启停取 AND**——任一边被用户停用过，新作业也停用（不静默复活用户
    关掉的行为）；**cron 不搬**（旧节奏对新作业是错的），走代码默认值。
  - **历史**：`job_runs` 里旧作业名的记录保留（仍可查），新作业从合并后开始记账。
  - **依赖边变化**：`push_and_monitor_free` **不声明** `depends_on`——10 分钟心跳
    已比 30 分钟推送门槛更细，上游触发不会带来更早推送。`depends_on` /
    `min_trigger_interval_sec` 机制保留但当前无作业使用（`GET /scheduler` 仍下发，
    值为 `null` / `0`）。
  - **BREAKING（对调用 `POST /scheduler/{job}/...` 的脚本）**：`push_free_torrents`
    / `monitor_free_window` 这两个 job 名不再存在——`toggle` / `cron` / `config`
    **404**，`run` 返 **200 + `ok=false`**（脚本要按 `ok` 判成败，不能只看状态码）；
    改用 `push_and_monitor_free`。`GET /scheduler` 的 `jobs[]` 里也不会再出现旧名。

    **回滚 / 恢复**（启动期迁移是**不可逆**的 `DELETE`）：

    - **删除前先留快照**（三条删除路径都留：合并 / 孤儿清理 / 改名迁移）：
      旧行内容写进**新表 `scheduler_job_settings_backup`**（`job_name` /
      `enabled` / `cron` / `reason` / `deleted_at`），**与 `DELETE` 在同一
      事务**里——要么都成、要么都回滚，绝不出现「删了却没记录」；同时打一条
      启动日志（`作业配置删除快照（…）`）作为人读线索。**快照表才是恢复依据**
      （容器日志会轮转、随重建而丢，不能当唯一依据）；
    - **合并失败时旧行不会被删**（`prune_orphaned_settings` 收到 `keep` 保护，
      下次启动自动重试）——此时**没有快照**（因为没删），旧行本身还在库里，
      直接查 `scheduler_job_settings` 即可；且失败会登记到 `startup_status`
      ——`/readyz` 的 `degradations` 里能看到 `job_settings_merge`；
    - **风险评估**（本次迁移涉及的两处 schema / 数据变更）：
      ① 新增 `scheduler_job_settings_backup` 表 = SQLite `CREATE TABLE`，
      **只建空表**，不改任何既有表结构、不重建索引（写锁毫秒级，**不停机**）；
      ② 删的行数 ≤ 3（两条旧作业 + `refresh_user_data` 一行），单条小事务；
      ③ 回滚本迁移本身 = 停容器 → 跑下面的还原 SQL → 启动（当前镜像用 ②；
      ① 需同时把镜像回退到 v2.0.x，否则启动期迁移会再次删除旧行）；回滚
      新表 = 留表无害（旧代码读不到）或 `DROP TABLE scheduler_job_settings_backup`；
    - **还原步骤**（停容器后用 sqlite3 执行）——**两条路径不等价**，按目标选：

      **② 还原用户设置到新作业（当前镜像上唯一生效的路径，推荐）**：
      保留合并后的单一作业，只把启停 / cron 改回去。启停按 **AND** 语义
      还原（与合并逻辑一致：任一旧作业被停用过，新作业也停用），**不能**
      只取单边值——否则用户关掉的推送会被静默复活。

      ```sql
      -- ② 还原到新作业（保留 push_and_monitor_free，只还原启停 / cron）
      --    启停取 AND：任一边 enabled = 0 则新作业也 0
      --    cron 取 monitor_free_window 的快照；若两条旧行的 cron 不同，
      --    没有「正确的那条」可自动还原 → 需要人工二选一后手改
      UPDATE scheduler_job_settings
         SET enabled = (SELECT MIN(enabled) FROM scheduler_job_settings_backup b
                         WHERE b.job_name IN ('push_free_torrents', 'monitor_free_window')),
             cron    = (SELECT cron FROM scheduler_job_settings_backup b
                         WHERE b.job_name = 'monitor_free_window')
       WHERE job_name = 'push_and_monitor_free';
      ```

      **① 彻底回退到旧版本（仅在同时把镜像回退到 v2.0.x 时有效）**：
      当前镜像**已不再注册** `push_free_torrents` / `monitor_free_window`，
      插回的旧行不会被任何作业读取，而且**下次启动的合并迁移会把它们再次
      合并 / 删除**（新作业行已存在时不覆盖，旧行的 `enabled` / `cron` 会被
      丢弃）——只跑 SQL 不换镜像等于没回滚。正确顺序是：
      **停容器 → 跑下面的 SQL → 启动 v2.0.x 旧镜像**（顺序不可反）。

      ```sql
      -- ① 还原成两条旧作业（必须先回退镜像到 v2.0.x，否则启动即被再删）
      INSERT OR REPLACE INTO scheduler_job_settings (job_name, enabled, cron, updated_at)
      SELECT job_name, enabled, cron, datetime('now', 'localtime')
      FROM scheduler_job_settings_backup
      WHERE job_name IN ('push_free_torrents', 'monitor_free_window');
      ```

      **还原后校验**：`SELECT * FROM scheduler_job_settings_backup;` 与
      `SELECT * FROM scheduler_job_settings;` 对照，确认 `enabled` 与
      `cron` 符合预期（AND 语义下两边都启用才会是 `enabled = 1`）。

- **作业触发新增「数据流」能力**（`depends_on` + `min_trigger_interval_sec`）：

  上游作业本轮**成功后**可主动唤醒下游（"数据流触发"），cron 退为兜底。语
  义是**触发时机**而非数据正确性前提：上游失败时下游照旧按自己的 cron 跑。

  **当前没有作业使用它**——原唯一用户 `push_free_torrents` 已与
  `monitor_free_window` 合并为 `push_and_monitor_free`（见上一条），合并后
  cron 心跳（10 分钟）比推送门槛（30 分钟）更细，挂边等于永不生效。机制与
  测试保留，供将来「真依赖 + 更粗 cron」的作业使用。

  **注意**：挂边时 `cron` 必须**显著宽于**门槛，否则边是空操作（上游成功
  的时刻永远差一点够不到门槛，而那一刻 cron 自己也会醒）。`GET /scheduler`
  会下发 `depends_on` / `min_trigger_interval_sec`，当前全为 `null` / `0`。

### Versioning & Deprecation

- **语义化版本影响：major（v3.0.0）**——调度重构**本身**只属 minor
  （`GET /scheduler` **只新增**字段
  （`module` / `module_title` / `modules[]` / `depends_on` /
  `min_trigger_interval_sec`），旧客户端忽略未知字段即可）；但**同批发布**
  还含「115 网盘支持整体移除」（删除端点 / 删除字段 / 迁移源收窄）——
  那是**真 major**，故整批按 **v3.0.0** 发布（不是 v2.1.0）。调度侧的破坏面
  **仅限**被移除的三个旧作业名（`refresh_user_data` / `push_free_torrents` /
  `monitor_free_window`）。失效**要按端点区分**：`toggle` / `cron` / `config`
  返 **404**（响亮失败，脚本会立刻报错）；`run` 返 **200 + `ok=false`**——
  **只查状态码的脚本会静默通过**，必须按 `ok` 判成败（与 2.0.0 那次
  「502 → 202」同属「状态码不再报错、判据要改」的一类，不能当无害升级）。
  端点对照表见下方「旧作业名的端点行为」。
- **弃用时间线**：旧作业名自 **v3.0.0 起立即不可调用**，**无兼容期**——面板自托管、
  前后端同版本发布，面板前端已在本 PR 内适配；**外部脚本须在升级镜像前改完**。

  | 旧作业名（已移除） | 新作业名 | 备注 |
  |---|---|---|
  | `refresh_user_data` | `fetch_all_sites` | 职责并入第二段「站点信息获取」 |
  | `push_free_torrents` | `push_and_monitor_free` | 与监测合并；启停取 AND |
  | `monitor_free_window` | `push_and_monitor_free` | 同上（两个旧名 → 一个新名） |

- **旧作业名的端点行为**（**不是所有端点都返 404**，脚本要按端点区分）：

  | 端点 | 旧作业名的响应 |
  |---|---|
  | `POST /scheduler/{job}/toggle` | **404**，detail `作业不存在：{job}` |
  | `POST /scheduler/{job}/cron` | **404**，detail `作业不存在：{job}` |
  | `GET /scheduler/{job}/config` | **404**，detail `作业不存在：{job}` |
  | `POST /scheduler/{job}/run` | **200** + `ok=false` + `error="unknown job: {job}"`（手动触发走 `run_now`，对未知作业名不抛 HTTP 异常——**必须按 `ok` 判成败**） |

- **`scheduler_job_settings` 的旧行**：启动期迁移把 `push_free_torrents` +
  `monitor_free_window` 合并成 `push_and_monitor_free` 一行（**启停取 AND**、
  **cron 不搬**）；`refresh_user_data` 的旧行按「孤儿清理」删除。迁移是**不可逆
  DELETE**——删除前把旧行内容**持久化到快照表 `scheduler_job_settings_backup`**
  （与 `DELETE` 同一事务，三条删除路径都留），并打一条启动日志
  （`作业配置删除快照（…）`）；恢复步骤见上文「免费种推送与免费窗口监测合并为
  一个作业 → 回滚 / 恢复」。
- **受影响调用方**：任何调用 `POST /scheduler/{job}/…`（手动触发 / 改 cron /
  改启停 / 看配置）的脚本与外部工具；`GET /scheduler` 的消费方只会看到
  `jobs[]` 少了三个名字、多了 `module` 等字段。
- **镜像 tag**：git tag `v3.0.0` → 镜像 tag `3.0.0` / `3.0`（见 `DEPLOY.md`）。
- **关联文档**：[`CHANGELOG.md`](CHANGELOG.md)（本页）；数据流方案与
  「实施后变更」见 [`docs/scheduler-dataflow.md`](docs/scheduler-dataflow.md)。

## [2.0.0] - 2026-11-21

### Changed（BREAKING）

- **手动推送端点：可重试的下载失败由 502 改为 202 + `deferred=true`**
  （`POST /torrent-index/{id}/push`，辅种域 `/api/v1/torrent-index/...`）。

  **破坏点**：站点**瞬时**异常（网络抖动、返回非 `.torrent` 的临时页）
  导致的下载失败，此前返回 **502**；现在返回 **202** 且响应体带
  `deferred=true`——含义是「**已受理，任务留在队列里自动重试**」，
  **不是失败**。实测多数会在几分钟内补推成功（2026-11-21 prod：12:05
  报 502，12:10 队列补推成功，用户看到的「失败」与最终结果不一致）。

  **迁移步骤**：

  1. 判定「是否失败」改看响应体字段 `deferred`：`true` = 已受理，
     **不要**当失败处理，也不要立即重复提交。
  2. 需要最终结果时，轮询任务队列 / 查拉取索引行的 `push_status`
     （`pushed` = 已推送成功）。
  3. **502 语义保留**：解析失败、致命错误（站点停用 / 下载器不可用）、
     站点的**永久失败**（凭据失效 / 详情页里没有下载地址）、以及
     **重试预算已用尽**（队列里的任务已成死信，不会自动再跑，需重新
     点击推送重置）——这四类仍返回 502。

  **受影响消费者**：面板「拉取索引」页的推送按钮（已适配 `deferred`）；
  批量推送端点 `POST /torrent-index/push-batch` 只入队不执行，语义不变；
  外部脚本若按 5xx 判定「推送失败」，需按上面第 1 步改。

  **版本与弃用**：按语义化版本属 **major（v2.0.0）**——HTTP **状态码语义**
  变了，外部脚本的「5xx = 失败」判定会**静默失效**（脚本不报错，只是把
  「已入队」当成失败），不能按 minor 让运维以为可无痛升级。旧 502 语义自
  v2.0.0 起**不再返回**，**无兼容期**（面板自托管、前后端同版本发布，面板
  前端已在本 PR 内适配）；**外部脚本须在升级镜像前改完**。镜像 tag：
  `v2.0.0` → `2.0.0` / `2.0`（见 `DEPLOY.md`）。

### Added

- 响应体新增 `deferred: bool` 字段（`POST /torrent-index/{id}/push`）。
  旧客户端忽略未知字段即可。

### Removed

- **辅种域「总览」页下线**（`/`）：侧栏的「总览」菜单项一并移除，**根路径
  `/` 现在重定向到 `/sites`**（辅种域第一个列表页）。后端
  `GET /api/v1/dashboard` 接口与 `dashboard_service` 一并删除（前端已无
  消费者）；媒体库域遗留的 `media/Dashboard.vue`（本就无路由引用）同时删除。
  - **统计信息的新查看位置**：启用站点 → 「站点」页；启用下载器 / 在途任务
    → 「下载器」页；索引总条数与免费类型分布 → 「拉取索引」页顶部的统计
    卡片（`GET /api/v1/torrent-index/stats`）；调度作业状态 → 「设置 →
    调度」；媒体条目数与总大小 → 「媒体库」页。

### Fixed

- **手动推送「重试已用尽」不再谎报 202**：队列里的重试预算用尽后任务
  已是死信，此时返回 202「已入队自动重试」与实际状态相反；改为返回
  **502** 并提示重新点击推送。
- **死信任务可手动重推**：幂等键命中死信任务时，`enqueue` 一律返回
  「已在推送队列中」，用户再点也推不上去；现在手动推送会**重置**死信
  任务（重试次数归零）并重新执行。
- **重置死信时同步清掉索引行的旧推送状态**：否则重推可能命中
  `push_status` 的幂等短路而「假成功」（种子压根没进下载器，死信却被
  成功掩埋）；清空后重推会真正执行，索引行的状态也与任务一致。
- **站点的永久失败不再伪装成「可重试」**：凭据失效、详情页里没有下载
  地址属于「重试也不会成功」，此前与瞬时故障混在一起统一报 202，用户
  白等重试；现在直接报错（502）并说明真实原因。
