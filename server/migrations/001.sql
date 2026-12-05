PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL,status TEXT NOT NULL,dataset TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS objects(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),category TEXT NOT NULL,name TEXT NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS object_lookup ON objects(project_id,category,created_at);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),model_id TEXT NOT NULL REFERENCES objects(id),operation TEXT NOT NULL,engine_id TEXT NOT NULL,status TEXT NOT NULL,phase TEXT NOT NULL,progress REAL,request TEXT NOT NULL,request_hash TEXT NOT NULL,created_at TEXT NOT NULL,started_at TEXT,finished_at TEXT,heartbeat_at TEXT,pid INTEGER,pid_time REAL,exit_code INTEGER,error TEXT,parent_job_id TEXT REFERENCES jobs(id),attempt INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS jobs_project ON jobs(project_id,created_at);
CREATE TABLE IF NOT EXISTS events(job_id TEXT NOT NULL REFERENCES jobs(id),seq INTEGER NOT NULL,time TEXT NOT NULL,kind TEXT NOT NULL,message TEXT NOT NULL,body TEXT NOT NULL,PRIMARY KEY(job_id,seq));
CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),job_id TEXT NOT NULL REFERENCES jobs(id),model_id TEXT NOT NULL REFERENCES objects(id),role TEXT NOT NULL,path TEXT NOT NULL,sha256 TEXT NOT NULL,size_bytes INTEGER NOT NULL,metadata TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(job_id,path));
PRAGMA user_version=1;
