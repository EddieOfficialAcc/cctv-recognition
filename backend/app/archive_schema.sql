-- Run in the SAME SQL Server database as app/schema.sql.
-- SQL Server 2016+; database compatibility level 130+ is required for OPENJSON.
-- Additive and rerunnable. No existing records or tables are deleted.
SET XACT_ABORT ON;
BEGIN TRANSACTION;

IF OBJECT_ID(N'dbo.storage_history', N'U') IS NULL
    CREATE TABLE dbo.storage_history (
        root_key CHAR(64) NOT NULL,
        sample_minute BIGINT NOT NULL,
        payload NVARCHAR(MAX) NOT NULL CHECK(ISJSON(payload)=1),
        PRIMARY KEY(root_key, sample_minute)
    );

IF OBJECT_ID(N'dbo.snapshot_control', N'U') IS NULL
    CREATE TABLE dbo.snapshot_control (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        owner VARCHAR(36) NOT NULL DEFAULT '',
        expires FLOAT NOT NULL DEFAULT 0,
        paused_until FLOAT NOT NULL DEFAULT 0,
        auto_analyze BIT NOT NULL DEFAULT 0
    );
IF NOT EXISTS (SELECT 1 FROM dbo.snapshot_control WHERE id=1)
    INSERT INTO dbo.snapshot_control(id) VALUES(1);

IF OBJECT_ID(N'dbo.snapshot_jobs', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.snapshot_jobs (
        id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        source VARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        input NVARCHAR(MAX) NOT NULL CHECK(ISJSON(input)=1),
        status VARCHAR(20) NOT NULL DEFAULT 'queued'
            CHECK(status IN ('queued','analyzing','completed','failed','stopped')),
        attempts INT NOT NULL DEFAULT 0,
        available FLOAT NOT NULL DEFAULT 0,
        message NVARCHAR(2000) NOT NULL DEFAULT '',
        result NVARCHAR(MAX) NULL CHECK(result IS NULL OR ISJSON(result)=1),
        created FLOAT NOT NULL,
        generation VARCHAR(32) NOT NULL DEFAULT ''
    );
    CREATE INDEX IX_snapshot_jobs_source ON dbo.snapshot_jobs(source, created, id);
    CREATE INDEX IX_snapshot_jobs_pending ON dbo.snapshot_jobs(status, available, created);
    CREATE INDEX IX_snapshot_jobs_status ON dbo.snapshot_jobs(source, status);
END;
IF OBJECT_ID(N'dbo.snapshot_stopped_sources', N'U') IS NULL
    CREATE TABLE dbo.snapshot_stopped_sources (
        source VARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY
    );
IF OBJECT_ID(N'dbo.snapshot_capture_stops', N'U') IS NULL
    CREATE TABLE dbo.snapshot_capture_stops (
        batch_id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL,
        brand VARCHAR(16) NOT NULL,
        PRIMARY KEY(batch_id, brand)
    );
IF OBJECT_ID(N'dbo.snapshot_captures', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.snapshot_captures (
        id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        recorder_key VARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        channel INT NOT NULL,
        captured FLOAT NOT NULL,
        path NVARCHAR(1024) NOT NULL,
        digest VARCHAR(64) NOT NULL
    );
    CREATE INDEX IX_snapshot_captures_lookup
        ON dbo.snapshot_captures(recorder_key, channel, captured DESC);
END;
IF OBJECT_ID(N'dbo.snapshot_comparisons', N'U') IS NULL
    CREATE TABLE dbo.snapshot_comparisons (
        job_id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        captured_at NVARCHAR(40) NULL,
        evidence VARBINARY(MAX) NULL
    );

IF OBJECT_ID(N'dbo.snapshot_catalog_state', N'U') IS NULL
    CREATE TABLE dbo.snapshot_catalog_state (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        imported BIT NOT NULL DEFAULT 0
    );
IF NOT EXISTS (SELECT 1 FROM dbo.snapshot_catalog_state WHERE id=1)
    INSERT INTO dbo.snapshot_catalog_state(id) VALUES(1);
IF OBJECT_ID(N'dbo.snapshot_catalog_pending', N'U') IS NULL
    CREATE TABLE dbo.snapshot_catalog_pending (
        id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY
    );
IF OBJECT_ID(N'dbo.snapshot_batches', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.snapshot_batches (
        id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        started FLOAT NOT NULL,
        day VARCHAR(10) NOT NULL,
        status VARCHAR(20) NOT NULL,
        schedule NVARCHAR(200) COLLATE Latin1_General_100_BIN2 NOT NULL,
        summary NVARCHAR(MAX) NOT NULL CHECK(ISJSON(summary)=1),
        shops INT NOT NULL
    );
    CREATE INDEX IX_snapshot_batches_recent ON dbo.snapshot_batches(started DESC, id DESC);
    CREATE INDEX IX_snapshot_batches_status ON dbo.snapshot_batches(status, started DESC);
    CREATE INDEX IX_snapshot_batches_day ON dbo.snapshot_batches(day, started DESC);
END;
IF OBJECT_ID(N'dbo.email_alert_recipients', N'U') IS NULL
    CREATE TABLE dbo.email_alert_recipients (
        address VARCHAR(254) NOT NULL PRIMARY KEY
    );
IF OBJECT_ID(N'dbo.email_alert_batches', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.email_alert_batches (
        batch_id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        available FLOAT NOT NULL DEFAULT 0,
        sent BIT NOT NULL DEFAULT 0,
        last_error NVARCHAR(200) NOT NULL DEFAULT ''
    );
    CREATE INDEX IX_email_alert_batches_pending ON dbo.email_alert_batches(sent, available, batch_id);
END;
IF OBJECT_ID(N'dbo.email_alert_deliveries', N'U') IS NULL
    CREATE TABLE dbo.email_alert_deliveries (
        batch_id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL,
        address VARCHAR(254) NOT NULL,
        PRIMARY KEY(batch_id, address)
    );
IF OBJECT_ID(N'dbo.snapshot_items', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.snapshot_items (
        id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        batch_id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL,
        shop NVARCHAR(50) COLLATE Latin1_General_100_BIN2 NOT NULL,
        region NVARCHAR(20) COLLATE Latin1_General_100_BIN2 NOT NULL,
        recorder INT NOT NULL,
        channel INT NOT NULL,
        camera NVARCHAR(100) NOT NULL,
        saved BIT NOT NULL,
        item NVARCHAR(MAX) NOT NULL CHECK(ISJSON(item)=1),
        path NVARCHAR(1024) NOT NULL,
        shop_search NVARCHAR(100) COLLATE Latin1_General_100_BIN2 NOT NULL,
        camera_search NVARCHAR(200) COLLATE Latin1_General_100_BIN2 NOT NULL
    );
    CREATE INDEX IX_snapshot_items_page
        ON dbo.snapshot_items(batch_id, saved, shop, region, recorder, channel, id);
END;

IF OBJECT_ID(N'dbo.review_scheduler', N'U') IS NULL
    CREATE TABLE dbo.review_scheduler (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        owner VARCHAR(36) NOT NULL DEFAULT '',
        expires FLOAT NOT NULL DEFAULT 0
    );
IF NOT EXISTS (SELECT 1 FROM dbo.review_scheduler WHERE id=1)
    INSERT INTO dbo.review_scheduler(id) VALUES(1);
IF OBJECT_ID(N'dbo.review_schedules', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.review_schedules (
        id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        definition NVARCHAR(MAX) NOT NULL CHECK(ISJSON(definition)=1),
        enabled BIT NOT NULL,
        next_run FLOAT NULL,
        revision INT NOT NULL,
        created FLOAT NOT NULL,
        managed BIT NOT NULL DEFAULT 0
    );
    CREATE INDEX IX_review_due ON dbo.review_schedules(enabled, next_run);
END;
IF OBJECT_ID(N'dbo.review_seed', N'U') IS NULL
    CREATE TABLE dbo.review_seed (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        seeded_at FLOAT NOT NULL
    );
IF OBJECT_ID(N'dbo.review_occurrences', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.review_occurrences (
        id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        schedule_id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL,
        schedule_name NVARCHAR(80) NOT NULL,
        scheduled_at FLOAT NOT NULL,
        finished_at FLOAT NULL,
        batch_id VARCHAR(36) COLLATE Latin1_General_100_BIN2 NOT NULL,
        status VARCHAR(20) NOT NULL,
        message NVARCHAR(1000) NOT NULL DEFAULT '',
        owner VARCHAR(36) NOT NULL,
        CONSTRAINT UQ_review_occurrence_slot UNIQUE(schedule_id, scheduled_at)
    );
    CREATE INDEX IX_review_occurrences_recent ON dbo.review_occurrences(scheduled_at DESC, id);
END;

IF OBJECT_ID(N'dbo.checking_rules', N'U') IS NULL
    CREATE TABLE dbo.checking_rules (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        definition NVARCHAR(MAX) NOT NULL CHECK(ISJSON(definition)=1),
        revision INT NOT NULL,
        updated_at NVARCHAR(40) NOT NULL
    );
IF OBJECT_ID(N'dbo.vision_config', N'U') IS NULL
    CREATE TABLE dbo.vision_config (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        endpoint NVARCHAR(2048) NOT NULL,
        deployment NVARCHAR(200) NOT NULL,
        api_key VARCHAR(4096) NULL,
        revision INT NOT NULL,
        dual_verification BIT NOT NULL DEFAULT 0,
        secondary NVARCHAR(MAX) NULL CHECK(secondary IS NULL OR ISJSON(secondary)=1)
    );
IF OBJECT_ID(N'dbo.channel_exclusions', N'U') IS NULL
    CREATE TABLE dbo.channel_exclusions (
        recorder_key VARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        channel INT NOT NULL,
        reason VARCHAR(20) NOT NULL,
        PRIMARY KEY(recorder_key, channel)
    );
IF OBJECT_ID(N'dbo.channel_observations', N'U') IS NULL
    CREATE TABLE dbo.channel_observations (
        recorder_key VARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL,
        channel INT NOT NULL,
        status VARCHAR(20) NOT NULL,
        message NVARCHAR(1000) NOT NULL,
        checked_at NVARCHAR(40) NOT NULL,
        available_once BIT NOT NULL,
        PRIMARY KEY(recorder_key, channel)
    );
IF OBJECT_ID(N'dbo.channel_imports', N'U') IS NULL
    CREATE TABLE dbo.channel_imports (
        report_id VARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY
    );
IF OBJECT_ID(N'dbo.channel_scan_state', N'U') IS NULL
    CREATE TABLE dbo.channel_scan_state (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        definition NVARCHAR(MAX) NOT NULL CHECK(ISJSON(definition)=1)
    );
IF OBJECT_ID(N'dbo.archive_migrations', N'U') IS NULL
    CREATE TABLE dbo.archive_migrations (
        name VARCHAR(64) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        completed_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
    );

IF OBJECT_ID(N'dbo.operational_branch_state', N'U') IS NULL
    CREATE TABLE dbo.operational_branch_state (
        id INT NOT NULL PRIMARY KEY CHECK(id=1),
        last_attempt_at DATETIME2 NULL,
        last_success_at DATETIME2 NULL,
        last_error NVARCHAR(200) NULL,
        last_scheduled_day DATE NULL,
        details_synced_at DATETIME2 NULL
    );
IF COL_LENGTH('dbo.operational_branch_state', 'details_synced_at') IS NULL
    ALTER TABLE dbo.operational_branch_state ADD details_synced_at DATETIME2 NULL;
IF NOT EXISTS (SELECT 1 FROM dbo.operational_branch_state WHERE id=1)
    INSERT INTO dbo.operational_branch_state(id) VALUES(1);
IF OBJECT_ID(N'dbo.operational_branches', N'U') IS NULL
    CREATE TABLE dbo.operational_branches (
        code NVARCHAR(50) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        name NVARCHAR(256) NOT NULL DEFAULT ''
    );
IF COL_LENGTH('dbo.operational_branches', 'name') IS NULL
    ALTER TABLE dbo.operational_branches ADD name NVARCHAR(256) NOT NULL DEFAULT '';
IF OBJECT_ID(N'dbo.closed_branches', N'U') IS NULL
    CREATE TABLE dbo.closed_branches (
        code NVARCHAR(50) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        name NVARCHAR(256) NOT NULL DEFAULT ''
    );

COMMIT TRANSACTION;
