"""DB 模型与迁移测试（Phase 0 集成层）。

覆盖建表、唯一约束、外键级联、幂等迁移。这些是「测试过了但 prod 崩」
的高发区——prod 的表结构是历史累积的（22 条 ALTER + 2 批时间迁移），
新库与老库结构必须一致。
"""

from __future__ import annotations

import pytest
from app.db.models import (
    CrossSeedOrphan,
    CrossSeedSnapshot,
    DownloaderInstance,
    Site,
    SiteUserData,
    TaskQueue,
    TorrentIndex,
)
from app.db.session import session_scope
from app.domain.enums import FreeType, PushStatus
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

# ------------------------------------------------------------------ 建表

async def test_create_all_builds_expected_tables(db: None) -> None:
    from app.db.session import get_engine

    def _tables(conn: object) -> set[str]:
        return set(inspect(conn).get_table_names())  # type: ignore[arg-type]

    async with get_engine().connect() as conn:
        tables = await conn.run_sync(_tables)
    expected = {
        "sites",
        "downloader_instances",
        "torrent_index",
        "task_queue",
        "app_runtime_params",
        "app_env_settings",
        "job_runs",
        "scheduler_job_settings",
        "scheduler_job_settings_backup",
        "site_user_data",
        "site_user_data_daily",
        "cross_seed_snapshot",
        "cross_seed_orphan",
    }
    assert expected <= tables


async def test_create_all_is_idempotent(db: None) -> None:
    """再跑一次建表不能报错（生产每次启动都会跑）。"""
    from app.db.bootstrap import db_bootstrap

    await db_bootstrap.create_all()


async def test_organize_history_dedupe_key_widening_keeps_rows(
    db: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """老库的单列唯一约束会被扩为 (source_path, target_path)，数据不丢。

    SQLite 无法 ALTER 掉 UNIQUE，迁移是「改名 → create_all 建新表 → 搬数据」。
    老表带着显式索引 ``idx_organize_history_status``（RENAME 不会改名，
    不先删会让 create_all 报 already exists → 启动崩溃循环）；
    NULL 的 ``created_at`` / ``updated_at`` 用北京时间兜底。
    """
    from app.db.bootstrap import db_bootstrap
    from app.db.models import OrganizeHistory
    from app.db.session import get_engine
    from sqlalchemy import text

    monkeypatch.setattr("app.core.timeutils.bj_now", lambda: "2099-01-01 12:00:00")

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE organize_history"))
        await conn.execute(
            text(
                "CREATE TABLE organize_history ("
                "id INTEGER PRIMARY KEY, source_path TEXT NOT NULL, "
                "target_path TEXT, action VARCHAR(16) NOT NULL DEFAULT 'copy', "
                "status VARCHAR(16) NOT NULL, media_type VARCHAR(16), "
                "tmdb_id INTEGER, title TEXT, year INTEGER, season INTEGER, "
                "episode INTEGER, error TEXT, organized_at VARCHAR(32), "
                "created_at VARCHAR(32), updated_at VARCHAR(32), "
                "CONSTRAINT uq_organize_history_source UNIQUE (source_path))"
            )
        )
        # 老库上已有显式索引：RENAME 不改索引名，必须先 DROP 才能重建
        await conn.execute(
            text(
                "CREATE INDEX idx_organize_history_status "
                "ON organize_history(status)"
            )
        )
        await conn.execute(
            text(
                "INSERT INTO organize_history "
                "(source_path, target_path, action, status) "
                "VALUES ('/src/a.mkv', '/mnt/lib/a.mkv', 'copy', 'success')"
            )
        )
        count = (
            await conn.execute(text("SELECT count(*) FROM organize_history"))
        ).scalar()
        assert count == 1

    await db_bootstrap.create_all()

    async with session_scope() as session:
        rows = list((await session.execute(select(OrganizeHistory))).scalars())
        assert [(r.source_path, r.target_path) for r in rows] == [
            ("/src/a.mkv", "/mnt/lib/a.mkv")
        ]
        # NULL 时间列按北京时间兜底（不能是 SQLite 的 UTC datetime('now')）
        assert rows[0].created_at == "2099-01-01 12:00:00"
        assert rows[0].updated_at == "2099-01-01 12:00:00"
        # 同源不同目标可以并存（旧约束下这里会 IntegrityError）
        session.add(
            OrganizeHistory(
                source_path="/src/a.mkv",
                target_path="/mnt/lib2/a.mkv",
                action="copy",
                status="success",
            )
        )

    # 新表上索引两侧都要对：状态索引重建成功、复合唯一约束在位
    async with engine.begin() as conn:
        index_rows = (
            await conn.execute(text("PRAGMA index_list(organize_history)"))
        ).all()
        index_cols: dict[str, list[str]] = {}
        for row in index_rows:
            cols = [
                str(col[2])
                for col in (
                    await conn.execute(text(f'PRAGMA index_info("{row[1]}")'))
                ).all()
            ]
            index_cols[str(row[1])] = cols
    assert "idx_organize_history_status" in index_cols
    assert ["source_path", "target_path"] in index_cols.values(), index_cols

    await db_bootstrap.create_all()  # 幂等：暂存表已消费，不再动表

    async with session_scope() as session:
        rows = list((await session.execute(select(OrganizeHistory))).scalars())
        assert len(rows) == 2, "迁移 + 新增后应保留两条（幂等重建不能丢数据）"
        assert {(r.source_path, r.target_path) for r in rows} == {
            ("/src/a.mkv", "/mnt/lib/a.mkv"),
            ("/src/a.mkv", "/mnt/lib2/a.mkv"),
        }


async def test_organize_history_stage_without_common_columns_is_kept(
    db: None, caplog: pytest.LogCaptureFixture
) -> None:
    """暂存表与新表零共同列时不 DROP：宁可留表续跑，也不能静默丢数据。"""
    from app.db.bootstrap import db_bootstrap
    from app.db.session import get_engine
    from sqlalchemy import text

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE organize_history"))
        # 模拟被手工改坏的暂存表：与模型列零交集
        await conn.execute(
            text("CREATE TABLE organize_history_old_dedupe (legacy_col TEXT)")
        )
        await conn.execute(
            text("INSERT INTO organize_history_old_dedupe VALUES ('keep-me')")
        )
    with caplog.at_level("ERROR", logger="app.db.bootstrap"):
        await db_bootstrap.create_all()
    assert any("无共同列" in r.getMessage() for r in caplog.records), (
        [r.getMessage() for r in caplog.records]
    )
    async with engine.begin() as conn:
        left = (
            await conn.execute(
                text("SELECT count(*) FROM organize_history_old_dedupe")
            )
        ).scalar()
    assert left == 1, "暂存表与数据都必须保留，供下次启动续跑"


async def test_organize_history_stage_kept_when_rows_were_dropped(
    db: None, caplog: pytest.LogCaptureFixture
) -> None:
    """``INSERT OR IGNORE`` 吞掉行时不 DROP 暂存表：它是唯一数据副本。"""
    from app.db.bootstrap import db_bootstrap
    from app.db.session import get_engine
    from sqlalchemy import text

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE organize_history"))
        # 暂存表里两行判重键完全相同：新表只收得下一行，计数必然不一致
        await conn.execute(
            text(
                "CREATE TABLE organize_history_old_dedupe ("
                "id INTEGER PRIMARY KEY, source_path TEXT NOT NULL, "
                "target_path TEXT, action VARCHAR(16) NOT NULL DEFAULT 'copy', "
                "status VARCHAR(16) NOT NULL, media_type VARCHAR(16), "
                "tmdb_id INTEGER, title TEXT, year INTEGER, season INTEGER, "
                "episode INTEGER, error TEXT, organized_at VARCHAR(32), "
                "created_at VARCHAR(32) NOT NULL DEFAULT '2026-01-01 00:00:00', "
                "updated_at VARCHAR(32) NOT NULL DEFAULT '2026-01-01 00:00:00')"
            )
        )
        for _ in range(2):
            await conn.execute(
                text(
                    "INSERT INTO organize_history_old_dedupe "
                    "(source_path, target_path, action, status) "
                    "VALUES ('/src/dup.mkv', '/mnt/lib/dup.mkv', 'copy', 'success')"
                )
            )
    with caplog.at_level("WARNING", logger="app.db.bootstrap"):
        await db_bootstrap.create_all()
    assert any(
        "暂存表" in r.getMessage() and "有 2 行" in r.getMessage()
        for r in caplog.records
    ), [r.getMessage() for r in caplog.records]
    async with engine.begin() as conn:
        left = (
            await conn.execute(
                text("SELECT count(*) FROM organize_history_old_dedupe")
            )
        ).scalar()
        migrated = (
            await conn.execute(text("SELECT count(*) FROM organize_history"))
        ).scalar()
    assert left == 2, "有行被丢弃时必须保留暂存表"
    assert migrated == 1


async def test_driver_media_exts_defaults(db: None) -> None:
    """新建存储源不传后缀时，三列都拿到 domain 层的默认清单。

    ``video_exts`` 一直有默认；``image_exts`` / ``data_exts`` 曾默认空串
    （附件静默不同步），2026-11-11 起也预填默认清单。
    """
    from app.db.models import Driver
    from app.domain.media_exts import (
        DEFAULT_DATA_EXTS,
        DEFAULT_IMAGE_EXTS,
        DEFAULT_VIDEO_EXTS,
    )

    async with session_scope() as session:
        session.add(Driver(name="d1", type="guangya", credential="{}", enabled=True))
        await session.commit()

    async with session_scope() as session:
        row = (
            await session.execute(select(Driver).where(Driver.name == "d1"))
        ).scalar_one()
        assert row.video_exts == DEFAULT_VIDEO_EXTS
        assert row.image_exts == DEFAULT_IMAGE_EXTS
        assert row.data_exts == DEFAULT_DATA_EXTS


async def test_torrent_index_unique_site_item(db: None) -> None:
    """(site_id, item_id) 唯一——upsert 的基础。"""
    async with session_scope() as session:
        site = Site(name="s1", domain="d1", adapter="generic")
        session.add(site)
        await session.flush()
        session.add(TorrentIndex(site_id=site.id, item_id="1", name="a"))
        await session.flush()

    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            site = (
                await session.execute(select(Site).where(Site.name == "s1"))
            ).scalar_one()
            session.add(TorrentIndex(site_id=site.id, item_id="1", name="dup"))


async def test_task_queue_idem_key_unique(db: None) -> None:
    """idem_key 唯一——幂等入队的基础。"""
    async with session_scope() as session:
        session.add(TaskQueue(idem_key="k1", kind="add_torrent", payload={}))
        await session.flush()

    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            session.add(TaskQueue(idem_key="k1", kind="add_torrent", payload={}))


async def test_site_user_data_has_no_hourly_columns(db: None) -> None:
    """时魔列已随功能删除：模型与建表都不应再有这四列。"""
    from sqlalchemy import text

    async with session_scope() as session:
        columns = {
            row[1]
            for row in (await session.execute(text("PRAGMA table_info(site_user_data)"))).all()
        }

    assert columns
    for name in (
        "hourly_bonus",
        "hourly_bonus_unit",
        "hourly_bonus_capped",
        "hourly_bonus_progress",
    ):
        assert name not in columns


async def test_site_user_data_unique_site_id(db: None) -> None:
    """site_user_data 每站一行（UNIQUE site_id）——FR-1.6 当前快照语义。"""
    async with session_scope() as session:
        site = Site(name="s1", domain="d1", adapter="generic")
        session.add(site)
        await session.flush()
        session.add(SiteUserData(site_id=site.id))
        await session.flush()

    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            site = (
                await session.execute(select(Site).where(Site.name == "s1"))
            ).scalar_one()
            session.add(SiteUserData(site_id=site.id))


async def test_site_name_unique(db: None) -> None:
    async with session_scope() as session:
        session.add(Site(name="dup", domain="d", adapter="generic"))
        await session.flush()

    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            session.add(Site(name="dup", domain="d2", adapter="generic"))


# ------------------------------------------------------- 辅种快照 cross_seed

async def test_cross_seed_snapshot_unique_downloader_id(db: None) -> None:
    """辅种快照每下载器一行（UNIQUE downloader_id）——当前快照语义。"""
    async with session_scope() as session:
        dl = DownloaderInstance(
            name="dl1", type="qbittorrent", url="http://x", is_cross_seed=True
        )
        session.add(dl)
        await session.flush()
        session.add(CrossSeedSnapshot(downloader_id=dl.id))
        await session.flush()

    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            dl = (
                await session.execute(
                    select(DownloaderInstance).where(
                        DownloaderInstance.name == "dl1"
                    )
                )
            ).scalar_one()
            session.add(CrossSeedSnapshot(downloader_id=dl.id))


async def test_deleting_downloader_cascades_snapshot(db: None) -> None:
    """删下载器 → 同事务删掉辅种快照（不留孤儿行）。

    FK 故意**不**带 ON DELETE CASCADE 当守卫——漏删会 IntegrityError，
    故删除流程必须显式清理。
    """
    from app.services.downloader_service import delete_downloader

    async with session_scope() as session:
        dl = DownloaderInstance(
            name="dl1", type="qbittorrent", url="http://x", is_cross_seed=True
        )
        session.add(dl)
        await session.flush()
        dl_id = dl.id
        session.add(CrossSeedSnapshot(downloader_id=dl_id))
        await session.flush()

    await delete_downloader(dl_id)

    async with session_scope() as session:
        rows = (await session.execute(select(CrossSeedSnapshot))).scalars().all()
        assert rows == [], "删下载器后不该留下孤儿快照行"


async def test_deleting_downloader_cascades_orphan_stats(db: None) -> None:
    """删下载器 → 同事务删掉孤儿统计行（不留孤儿行）。

    ``cross_seed_orphan`` 是**后加**的表（孤儿文件统计），FK 同样不带
    ``ON DELETE CASCADE``。删除流程最初只删了 ``cross_seed_snapshot``
    → 删有孤儿统计行的下载器直接 IntegrityError 500（实测 dev 环境
    删 tr-172 复现）。

    新增任何 ``downloader_id`` FK 表时**必须**同步加进级联删除，
    本测试就是那道守卫。
    """
    from app.services.downloader_service import delete_downloader

    async with session_scope() as session:
        dl = DownloaderInstance(
            name="dl1", type="qbittorrent", url="http://x", is_cross_seed=True
        )
        session.add(dl)
        await session.flush()
        dl_id = dl.id
        # 两张子表各一行——两张都必须被级联删
        session.add(CrossSeedSnapshot(downloader_id=dl_id))
        session.add(CrossSeedOrphan(downloader_id=dl_id))
        await session.flush()

    await delete_downloader(dl_id)

    async with session_scope() as session:
        snaps = (await session.execute(select(CrossSeedSnapshot))).scalars().all()
        orphans = (await session.execute(select(CrossSeedOrphan))).scalars().all()
        assert snaps == [], "删下载器后不该留下孤儿快照行"
        assert orphans == [], "删下载器后不该留下孤儿统计行"


async def test_unmarking_cross_seed_deletes_snapshot(db: None) -> None:
    """取消辅种标记 → 删掉快照（不再是辅种，快照无意义）。"""
    from app.services.downloader_service import update_downloader

    async with session_scope() as session:
        dl = DownloaderInstance(
            name="dl1", type="qbittorrent", url="http://x", is_cross_seed=True
        )
        session.add(dl)
        await session.flush()
        dl_id = dl.id
        session.add(CrossSeedSnapshot(downloader_id=dl_id))
        await session.flush()

    await update_downloader(dl_id, is_cross_seed=False)

    async with session_scope() as session:
        rows = (await session.execute(select(CrossSeedSnapshot))).scalars().all()
        assert rows == []


async def test_cross_seed_orphan_unique_downloader_id(db: None) -> None:
    """孤儿统计每下载器一行（UNIQUE downloader_id）——当前快照语义。"""
    async with session_scope() as session:
        dl = DownloaderInstance(
            name="dl1", type="qbittorrent", url="http://x", is_cross_seed=True
        )
        session.add(dl)
        await session.flush()
        session.add(CrossSeedOrphan(downloader_id=dl.id))
        await session.flush()

    with pytest.raises(IntegrityError):
        async with session_scope() as session:
            dl = (
                await session.execute(
                    select(DownloaderInstance).where(
                        DownloaderInstance.name == "dl1"
                    )
                )
            ).scalar_one()
            session.add(CrossSeedOrphan(downloader_id=dl.id))


# ------------------------------------------------------------------ 枚举

def test_free_type_values_are_stable() -> None:
    """free_type 字符串是 DB 里的持久化值，改名会丢历史数据。"""
    assert FreeType.TIMED == "freeleech_timed"
    assert FreeType.PERMANENT == "freeleech_permanent"
    assert FreeType.TWOU_TIMED == "twoup_timed"
    assert FreeType.NEUTRAL == "neutral_leech"
    assert FreeType.UNKNOWN == "unknown"
    assert FreeType.REFUND == "refund"


def test_push_status_values_are_stable() -> None:
    assert PushStatus.PUSHED == "pushed"
    assert PushStatus.FAILED == "failed"


# ------------------------------------------------------------------ 迁移

async def test_adapter_value_migration_is_idempotent(db: None) -> None:
    """generic → mteam 的值迁移跑两次都安全。"""
    from app.db.migrations import migrate_adapter_values

    await migrate_adapter_values()
    await migrate_adapter_values()

    async with session_scope() as session:
        rows = (await session.execute(select(Site))).scalars().all()
        assert all(r.adapter != "generic" for r in rows)


async def test_backfill_upload_concurrency_is_idempotent(db: None) -> None:
    """concurrency 占位值 1 → 4 的**一次性**回填。

    - 占位行（1）→ 4；用户显式设过的其它值（8）不动
    - 标记已写 → 再跑不改任何行（用户改回 1 也不会被覆盖）
    """
    from app.db.migrations import backfill_upload_concurrency
    from app.db.models import Driver, UploadTask
    from sqlalchemy import text

    async with session_scope() as session:
        driver = Driver(
            name="d1", type="guangya", credential="{}", enabled=True,
            created_at="2026-11-07 00:00:00", updated_at="2026-11-07 00:00:00",
        )
        session.add(driver)
        await session.flush()
        now = "2026-11-07 00:00:00"
        session.add(
            UploadTask(
                name="占位任务", driver_id=driver.id, watch_root="/tmp/x",
                concurrency=1, created_at=now, updated_at=now,
            )
        )
        session.add(
            UploadTask(
                name="用户设过的任务", driver_id=driver.id, watch_root="/tmp/y",
                concurrency=8, created_at=now, updated_at=now,
            )
        )
        await session.flush()
        # **重置 user_version**——fixture 起库时 create_all 已跑过一次回填
        # （当时表还是空的，白把版本提到了 1）。归零 = 模拟「升级前的旧库」。
        await session.execute(text("PRAGMA user_version = 0"))
        await session.flush()

    await backfill_upload_concurrency()

    async with session_scope() as session:
        rows = (await session.execute(select(UploadTask))).scalars().all()
        by_name = {r.name: r.concurrency for r in rows}
        assert by_name["占位任务"] == 4
        assert by_name["用户设过的任务"] == 8

    # 模拟用户显式改回 1，再跑回填 → **不能被覆盖**（一次性标记）
    async with session_scope() as session:
        row = (
            await session.execute(
                select(UploadTask).where(UploadTask.name == "占位任务")
            )
        ).scalar_one()
        row.concurrency = 1
    await backfill_upload_concurrency()

    async with session_scope() as session:
        row = (
            await session.execute(
                select(UploadTask).where(UploadTask.name == "占位任务")
            )
        ).scalar_one()
        assert row.concurrency == 1


async def test_backfill_discount_pct_is_idempotent(db: None) -> None:
    """discount_pct 回填跑两次结果一致（不重复覆盖已填值）。"""
    from app.db.migrations import backfill_discount_pct

    async with session_scope() as session:
        site = Site(name="s1", domain="d1", adapter="generic")
        session.add(site)
        await session.flush()
        session.add(
            TorrentIndex(
                site_id=site.id,
                item_id="1",
                name="perm",
                free_type=FreeType.PERMANENT,
                discount_pct=None,
            )
        )
        await session.flush()

    await backfill_discount_pct()
    await backfill_discount_pct()

    async with session_scope() as session:
        row = (
            await session.execute(select(TorrentIndex).where(TorrentIndex.item_id == "1"))
        ).scalar_one()
        assert row.discount_pct == 100


async def test_delete_offline_env_settings_is_idempotent(db: None) -> None:
    """「离线下载」废弃后清掉 app_env_settings 里的三项残留行。

    - 三个 offline_* 行被删净（含那个死密钥）
    - 其它配置行**不动**
    - 再跑一次仍安全（行不存在 = 删 0 行）
    """
    from app.db.migrations import delete_offline_env_settings
    from app.db.models import AppEnvSetting

    async with session_scope() as session:
        session.add(AppEnvSetting(key="offline_hmac_secret", value="dead-secret"))
        session.add(AppEnvSetting(key="offline_public_base", value="http://old"))
        session.add(AppEnvSetting(key="offline_files_root", value="/mnt/old"))
        session.add(AppEnvSetting(key="cross_seed_scan_dirs", value="/keep/me"))
        await session.flush()

    await delete_offline_env_settings()
    await delete_offline_env_settings()

    async with session_scope() as session:
        rows = (await session.execute(select(AppEnvSetting))).scalars().all()
        keys = {r.key for r in rows}
    assert "offline_hmac_secret" not in keys
    assert "offline_public_base" not in keys
    assert "offline_files_root" not in keys
    assert "cross_seed_scan_dirs" in keys


# ------------------------------------------------------------------ 模块拆分

async def test_session_module_has_no_migration_logic(db: None) -> None:
    """session.py 只管 engine 生命周期——迁移逻辑应在 migrations.py。

    防止后续把迁移又塞回 session.py（那正是这次拆分要解决的问题）。
    """
    from pathlib import Path

    src = Path("app/db/session.py").read_text(encoding="utf-8")
    assert "ALTER TABLE" not in src
    assert "discount_pct" not in src
    assert "migrate_datetime" not in src


async def test_bootstrap_module_exists_and_exports(db: None) -> None:
    from app.db.bootstrap import DbBootstrap, db_bootstrap

    assert isinstance(db_bootstrap, DbBootstrap)
    assert hasattr(db_bootstrap, "create_all")
    assert hasattr(db_bootstrap, "healthcheck")


async def test_bootstrap_create_all_is_idempotent(db: None) -> None:
    """建表 + 迁移连跑两次不报错。"""
    from app.db.bootstrap import db_bootstrap

    await db_bootstrap.create_all()
    await db_bootstrap.create_all()


async def test_bootstrap_healthcheck_true(db: None) -> None:
    from app.db.bootstrap import db_bootstrap

    assert await db_bootstrap.healthcheck() is True


async def test_alter_statements_have_kinds(db: None) -> None:
    """每条 ALTER 必须声明类型——决定失败如何处理。

    之前 22 条 ALTER 全被 suppress(Exception) 包着，真失败也静默。
    """
    from app.db.bootstrap import _ALTER_STATEMENTS

    assert _ALTER_STATEMENTS
    kinds = {kind for kind, _ in _ALTER_STATEMENTS}
    assert kinds <= {"add_column", "drop_column", "rename_column", "create_index"}
    for kind, stmt in _ALTER_STATEMENTS:
        assert kind in kinds
        assert stmt.startswith("ALTER TABLE") or stmt.startswith("CREATE INDEX")


async def test_breaker_until_alter_present(db: None) -> None:
    """熔断字段的 ALTER 必须还在（拆分时别漏）。"""
    from app.db.bootstrap import _ALTER_STATEMENTS

    stmts = [s for _, s in _ALTER_STATEMENTS]
    assert any("ADD COLUMN breaker_until" in s for s in stmts)


# ------------------------------------------------------------------ 索引

async def test_expected_indexes_exist(db: None) -> None:
    from app.db.session import get_engine

    def _indexes(conn: object) -> set[str]:
        return {i["name"] for i in inspect(conn).get_indexes("torrent_index")}  # type: ignore[arg-type]

    async with get_engine().connect() as conn:
        names = await conn.run_sync(_indexes)
    assert "ix_torrent_index_push_status" in names
    assert "ix_torrent_index_last_seen" in names


# ------------------------------------------------------------------ 熔断字段

async def test_sites_has_breaker_until_column(db: None) -> None:
    """熔断状态落在 sites 表（站点级状态）。"""
    from app.db.session import get_engine

    def _cols(conn: object) -> list[str]:
        return [c["name"] for c in inspect(conn).get_columns("sites")]  # type: ignore[arg-type]

    async with get_engine().connect() as conn:
        cols = await conn.run_sync(_cols)
    assert "breaker_until" in cols


async def test_breaker_until_defaults_to_null(db: None) -> None:
    """新建站点默认未熔断。"""
    async with session_scope() as session:
        site = Site(name="s1", domain="d1", adapter="generic")
        session.add(site)
        await session.flush()
        assert site.breaker_until is None


async def test_breaker_until_is_persisted(db: None) -> None:
    async with session_scope() as session:
        site = Site(name="s1", domain="d1", adapter="generic", breaker_until="2026-10-21 20:00:00")
        session.add(site)
        await session.flush()
        site_id = site.id

    async with session_scope() as session:
        row = (await session.execute(select(Site).where(Site.id == site_id))).scalar_one()
        assert row.breaker_until == "2026-10-21 20:00:00"
