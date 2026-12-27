-- 设计附件；仅供空白 SQLite fixture 校验，未应用到业务数据库。
-- 安装器须在同一 BEGIN IMMEDIATE 事务中执行并登记 checksum；禁止 executescript 隐式提交。
CREATE TABLE echo_migrations(version TEXT PRIMARY KEY, checksum TEXT NOT NULL, applied_at REAL NOT NULL);
CREATE TABLE echo_settings(
 owner_id TEXT PRIMARY KEY REFERENCES users(id), enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
 timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai' CHECK(timezone='Asia/Shanghai'), generate_time TEXT NOT NULL DEFAULT '01:30',
 enabled_from_day TEXT, include_suggestions INTEGER NOT NULL DEFAULT 1 CHECK(include_suggestions IN (0,1)),
 auto_late_days INTEGER NOT NULL DEFAULT 7 CHECK(auto_late_days BETWEEN 0 AND 30), scope_json TEXT NOT NULL DEFAULT '{}',
 settings_version INTEGER NOT NULL DEFAULT 1, updated_at REAL NOT NULL, next_due_at REAL
);
CREATE INDEX echo_settings_due ON echo_settings(next_due_at,owner_id) WHERE enabled=1;
CREATE TABLE echo_source_registry(
 owner_id TEXT NOT NULL, source_kind TEXT NOT NULL CHECK(source_kind IN ('recording','document')),
 source_id TEXT NOT NULL, ingestion_day TEXT NOT NULL, ingested_at REAL NOT NULL, event_at REAL,
 date_basis TEXT NOT NULL CHECK(date_basis IN ('user_confirmed','recorded','unknown')),
 source_stamp TEXT NOT NULL, current_binding_json TEXT NOT NULL, ready_state TEXT NOT NULL,
 excluded INTEGER NOT NULL DEFAULT 0 CHECK(excluded IN (0,1)), deleted INTEGER NOT NULL DEFAULT 0 CHECK(deleted IN (0,1)),
 registry_version INTEGER NOT NULL DEFAULT 1, updated_at REAL NOT NULL,
 PRIMARY KEY(owner_id,source_kind,source_id), FOREIGN KEY(owner_id) REFERENCES users(id)
);
CREATE INDEX echo_source_day ON echo_source_registry(owner_id,ingestion_day,source_kind,source_id);
CREATE TABLE echo_days(
 owner_id TEXT NOT NULL, id TEXT NOT NULL, local_date TEXT NOT NULL, timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',
 policy_version TEXT NOT NULL DEFAULT 'ingestion-v1', window_start_utc REAL NOT NULL, window_end_utc REAL NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('scheduled','waiting_sources','queued','running','ready','partial','failed','empty','invalidated')),
 current_revision INTEGER, read_revision INTEGER NOT NULL DEFAULT 0, change_seq INTEGER NOT NULL DEFAULT 0,
 dirty_at REAL, updated_at REAL NOT NULL, PRIMARY KEY(owner_id,id),
 UNIQUE(owner_id,local_date,timezone,policy_version),CHECK(window_end_utc>window_start_utc),
 FOREIGN KEY(owner_id) REFERENCES users(id)
);
CREATE INDEX echo_days_page ON echo_days(owner_id,local_date DESC,id DESC);
CREATE TABLE echo_revisions(
 owner_id TEXT NOT NULL, echo_id TEXT NOT NULL, revision INTEGER NOT NULL, input_hash TEXT NOT NULL,
 generation_key TEXT NOT NULL, prompt_version TEXT NOT NULL, model TEXT NOT NULL,
 body_json TEXT NOT NULL, coverage_json TEXT NOT NULL, binding_json TEXT NOT NULL,
 visibility TEXT NOT NULL DEFAULT 'visible' CHECK(visibility IN ('visible','revoked')),
 created_at REAL NOT NULL, PRIMARY KEY(owner_id,echo_id,revision),UNIQUE(owner_id,echo_id,generation_key),
 FOREIGN KEY(owner_id,echo_id) REFERENCES echo_days(owner_id,id)
);
CREATE TABLE echo_revision_sources(
 owner_id TEXT NOT NULL, echo_id TEXT NOT NULL, revision INTEGER NOT NULL, source_kind TEXT NOT NULL, source_id TEXT NOT NULL,
 source_stamp TEXT NOT NULL, binding_json TEXT NOT NULL, disposition TEXT NOT NULL,
 chunks_total INTEGER NOT NULL DEFAULT 0, chunks_processed INTEGER NOT NULL DEFAULT 0,
 PRIMARY KEY(owner_id,echo_id,revision,source_kind,source_id),
 FOREIGN KEY(owner_id,echo_id,revision) REFERENCES echo_revisions(owner_id,echo_id,revision),
 FOREIGN KEY(owner_id,source_kind,source_id) REFERENCES echo_source_registry(owner_id,source_kind,source_id)
);
CREATE INDEX echo_reverse_sources ON echo_revision_sources(owner_id,source_kind,source_id,echo_id,revision);
CREATE TABLE echo_extractions(
 owner_id TEXT NOT NULL, source_kind TEXT NOT NULL, source_id TEXT NOT NULL, source_stamp TEXT NOT NULL,
 extractor_version TEXT NOT NULL, chunk_id TEXT NOT NULL, state TEXT NOT NULL,
 facts_json TEXT, coverage_json TEXT NOT NULL, token_in INTEGER NOT NULL DEFAULT 0, token_out INTEGER NOT NULL DEFAULT 0,
 created_at REAL NOT NULL, PRIMARY KEY(owner_id,source_kind,source_id,source_stamp,extractor_version,chunk_id),
 FOREIGN KEY(owner_id,source_kind,source_id) REFERENCES echo_source_registry(owner_id,source_kind,source_id)
);
CREATE TABLE echo_jobs(
 owner_id TEXT NOT NULL, id TEXT NOT NULL, echo_id TEXT NOT NULL, generation_key TEXT NOT NULL, input_hash TEXT NOT NULL,
 expected_change_seq INTEGER NOT NULL, stage TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('queued','leased','retry_wait','succeeded','failed','cancelled','superseded')),
 attempts INTEGER NOT NULL DEFAULT 0, lease_token TEXT, lease_until REAL, next_run_at REAL NOT NULL,
 checkpoint_json TEXT NOT NULL DEFAULT '{}', progress_json TEXT NOT NULL DEFAULT '{}', last_error_code TEXT,
 token_in INTEGER NOT NULL DEFAULT 0, token_out INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, updated_at REAL NOT NULL,
 PRIMARY KEY(owner_id,id),UNIQUE(owner_id,echo_id,generation_key),FOREIGN KEY(owner_id,echo_id) REFERENCES echo_days(owner_id,id)
);
CREATE INDEX echo_jobs_due ON echo_jobs(state,next_run_at,lease_until);
CREATE UNIQUE INDEX echo_one_active ON echo_jobs(owner_id,echo_id) WHERE state IN ('queued','leased','retry_wait');
CREATE TABLE echo_outbox(
 id INTEGER PRIMARY KEY AUTOINCREMENT,owner_id TEXT NOT NULL,source_kind TEXT NOT NULL,source_id TEXT NOT NULL,
 event_kind TEXT NOT NULL,source_stamp TEXT,event_key TEXT NOT NULL UNIQUE,created_at REAL NOT NULL,
 processed_at REAL,attempts INTEGER NOT NULL DEFAULT 0,last_error_code TEXT
);
CREATE INDEX echo_outbox_pending ON echo_outbox(id) WHERE processed_at IS NULL;
CREATE TABLE echo_feedback(
 owner_id TEXT NOT NULL,id TEXT NOT NULL,echo_id TEXT NOT NULL,revision INTEGER NOT NULL,item_id TEXT NOT NULL,
 evidence_key TEXT NOT NULL,action TEXT NOT NULL CHECK(action IN ('correct','hide','ignore','restore')),
 corrected_json TEXT,feedback_version INTEGER NOT NULL,created_at REAL NOT NULL,
 PRIMARY KEY(owner_id,id),UNIQUE(owner_id,echo_id,feedback_version),
 FOREIGN KEY(owner_id,echo_id,revision) REFERENCES echo_revisions(owner_id,echo_id,revision)
);
CREATE INDEX echo_feedback_overlay ON echo_feedback(owner_id,echo_id,feedback_version);
CREATE TABLE echo_commands(
 owner_id TEXT NOT NULL,request_id TEXT NOT NULL,route TEXT NOT NULL,body_hash TEXT NOT NULL,
 response_json TEXT NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(owner_id,request_id),FOREIGN KEY(owner_id) REFERENCES users(id)
);
-- P1b 通用纯文稿来源；同库独立迁移。UTF-8 文本与 Markdown，Markdown 当正文数据处理。
CREATE TABLE imported_documents(
 owner_id TEXT NOT NULL REFERENCES users(id),id TEXT NOT NULL,title TEXT NOT NULL,
 ingested_at REAL NOT NULL,current_revision INTEGER NOT NULL DEFAULT 1,
 event_at REAL,date_basis TEXT NOT NULL DEFAULT 'unknown' CHECK(date_basis IN ('user_confirmed','unknown')),
 timezone TEXT NOT NULL DEFAULT 'Asia/Shanghai',deleted_at REAL,created_request_id TEXT NOT NULL,
 PRIMARY KEY(owner_id,id),UNIQUE(owner_id,created_request_id)
);
CREATE INDEX imported_document_day ON imported_documents(owner_id,ingested_at DESC,id DESC) WHERE deleted_at IS NULL;
CREATE TABLE imported_document_revisions(
 owner_id TEXT NOT NULL,document_id TEXT NOT NULL,revision INTEGER NOT NULL,
 content TEXT NOT NULL,content_hash TEXT NOT NULL,content_type TEXT NOT NULL CHECK(content_type IN ('text/plain','text/markdown')),
 created_at REAL NOT NULL,PRIMARY KEY(owner_id,document_id,revision),
 FOREIGN KEY(owner_id,document_id) REFERENCES imported_documents(owner_id,id)
);
CREATE TABLE echo_changes(seq INTEGER PRIMARY KEY AUTOINCREMENT,owner_id TEXT NOT NULL,echo_id TEXT NOT NULL,revision INTEGER,state TEXT NOT NULL,created_at REAL NOT NULL);
CREATE INDEX echo_changes_owner ON echo_changes(owner_id,seq);
CREATE TABLE echo_budget(owner_id TEXT NOT NULL,local_date TEXT NOT NULL,token_in INTEGER NOT NULL DEFAULT 0,token_out INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(owner_id,local_date));
