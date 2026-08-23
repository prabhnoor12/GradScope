"""Tenant-scoped dataset registry, immutable commits, refs, and diffs."""
from __future__ import annotations
import hashlib, json, time, uuid, csv, os

def _manifest_hash(manifest):
    normalized = sorted((dict(item) for item in (manifest or [])), key=lambda x: x.get("path", ""))
    return hashlib.sha256(json.dumps(normalized, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

def _commit_id(manifest_hash): return "ds_" + manifest_hash[:24]

class DatasetRepository:
    def create_dataset(self, org_id, project_id, name, description, actor_id): raise NotImplementedError
    def create_commit(self, dataset_id, manifest, source_uri, message, actor_id, run_id=None): raise NotImplementedError
    def list_datasets(self, org_id, project_id): raise NotImplementedError
    def list_commits(self, dataset_id, limit=100): raise NotImplementedError
    def get_commit(self, dataset_id, commit_id): raise NotImplementedError
    def set_ref(self, dataset_id, name, commit_id, actor_id): raise NotImplementedError
    def rollback(self, dataset_id, name, commit_id, actor_id): return self.set_ref(dataset_id, name, commit_id, actor_id)
    def diff(self, dataset_id, a, b): raise NotImplementedError
    def lineage(self, dataset_id, commit_id): raise NotImplementedError
    def process_pending(self, limit=25): return 0

class SQLiteDatasetRepository(DatasetRepository):
    def __init__(self):
        from ..storage import Storage
        Storage.init(); self.storage=Storage; self._schema()
    def _schema(self):
        c=self.storage._conn
        c.execute("CREATE TABLE IF NOT EXISTS datasets(dataset_id TEXT PRIMARY KEY,organization_id TEXT NOT NULL,project_id TEXT NOT NULL,name TEXT NOT NULL,description TEXT,created_by TEXT NOT NULL,created_at INTEGER NOT NULL,archived_at INTEGER)")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_datasets_scope_name ON datasets(organization_id,project_id,name)")
        c.execute("CREATE TABLE IF NOT EXISTS dataset_commits(commit_id TEXT PRIMARY KEY,dataset_id TEXT NOT NULL,parent_commit_id TEXT,manifest_hash TEXT NOT NULL, status TEXT NOT NULL,source_uri TEXT,message TEXT,created_by TEXT NOT NULL,created_at INTEGER NOT NULL,completed_at INTEGER,error TEXT,run_id TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS dataset_files(commit_id TEXT NOT NULL,path TEXT NOT NULL,uri TEXT,checksum TEXT,size_bytes INTEGER,row_count INTEGER,schema_hash TEXT,metadata TEXT NOT NULL,PRIMARY KEY(commit_id,path))")
        c.execute("CREATE TABLE IF NOT EXISTS dataset_refs(dataset_id TEXT NOT NULL,ref_name TEXT NOT NULL,commit_id TEXT NOT NULL,ref_type TEXT NOT NULL,created_by TEXT NOT NULL,updated_at INTEGER NOT NULL,PRIMARY KEY(dataset_id,ref_name))")
        c.execute("CREATE TABLE IF NOT EXISTS dataset_statistics(commit_id TEXT NOT NULL,column_name TEXT NOT NULL,data_type TEXT,null_count INTEGER,distinct_count INTEGER,min_value REAL,max_value REAL,mean_value REAL,stddev REAL,distribution TEXT,computed_at INTEGER NOT NULL,PRIMARY KEY(commit_id,column_name))")
        c.execute("CREATE TABLE IF NOT EXISTS dataset_lineage(commit_id TEXT NOT NULL,run_id TEXT,release_id TEXT,issue_id TEXT,incident_id TEXT,relation_type TEXT NOT NULL,created_at INTEGER NOT NULL)"); c.commit()
    def create_dataset(self,org_id,project_id,name,description,actor_id):
        did="dset_"+uuid.uuid4().hex[:24]; now=int(time.time()); self.storage._conn.execute("INSERT INTO datasets VALUES(?,?,?,?,?,?,?,NULL)",(did,org_id,project_id,name.strip(),description,actor_id,now)); self.storage._conn.commit(); return {"dataset_id":did,"organization_id":org_id,"project_id":project_id,"name":name.strip(),"description":description,"created_by":actor_id,"created_at":now}
    def dataset_scope(self,dataset_id):
        row=self.storage._conn.execute("SELECT organization_id,project_id FROM datasets WHERE dataset_id=? AND archived_at IS NULL",(dataset_id,)).fetchone(); return {"organization_id":row[0],"project_id":row[1]} if row else None
    def create_commit(self,dataset_id,manifest,source_uri,message,actor_id,run_id=None):
        if not isinstance(manifest,list) or len(manifest)>100000: raise ValueError("manifest must be a bounded list")
        paths=[]
        for item in manifest:
            if not isinstance(item,dict) or not item.get("path") or item["path"].startswith(("/","\\")) or ".." in item["path"].replace("\\","/").split("/"): raise ValueError("invalid manifest path")
            if item["path"] in paths: raise ValueError("duplicate manifest path")
            paths.append(item["path"])
        mh=_manifest_hash(manifest); cid=_commit_id(mh); now=int(time.time()); parent=self.storage._conn.execute("SELECT commit_id FROM dataset_commits WHERE dataset_id=? ORDER BY created_at DESC LIMIT 1",(dataset_id,)).fetchone(); parent=parent[0] if parent else None
        self.storage._conn.execute("INSERT INTO dataset_commits VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(cid,dataset_id,parent,mh,"pending",source_uri,message,actor_id,now,None,None,run_id))
        for item in manifest: self.storage._conn.execute("INSERT INTO dataset_files VALUES(?,?,?,?,?,?,?,?)",(cid,item["path"],item.get("uri") or source_uri,item.get("checksum"),item.get("size_bytes"),item.get("row_count"),item.get("schema_hash"),json.dumps(item.get("metadata") or {})))
        if run_id: self.storage._conn.execute("INSERT INTO dataset_lineage(commit_id,run_id,relation_type,created_at) VALUES(?,?,?,?)",(cid,run_id,"consumed_by_run",now))
        self.storage._conn.commit(); return {"commit_id":cid,"dataset_id":dataset_id,"parent_commit_id":parent,"manifest_hash":mh,"status":"pending","created_at":now,"file_count":len(manifest)}
    def list_datasets(self,org_id,project_id):
        rows=self.storage._conn.execute("SELECT dataset_id, name, description, created_by, created_at, archived_at FROM datasets WHERE organization_id=? AND project_id=? ORDER BY created_at DESC",(org_id,project_id)).fetchall(); keys=("dataset_id","name","description","created_by","created_at","archived_at"); return [dict(zip(keys,r)) for r in rows]
    def list_commits(self,dataset_id,limit=100):
        rows=self.storage._conn.execute("SELECT commit_id,parent_commit_id,manifest_hash,status,source_uri,message,created_by,created_at,completed_at,error,run_id FROM dataset_commits WHERE dataset_id=? ORDER BY created_at DESC LIMIT ?",(dataset_id,max(1,min(int(limit),1000)))).fetchall(); keys=("commit_id","parent_commit_id","manifest_hash","status","source_uri","message","created_by","created_at","completed_at","error","run_id"); return [dict(zip(keys,r)) for r in rows]
    def get_commit(self,dataset_id,commit_id):
        row=self.storage._conn.execute("SELECT commit_id,parent_commit_id,manifest_hash,status,source_uri,message,created_by,created_at,completed_at,error,run_id FROM dataset_commits WHERE dataset_id=? AND commit_id=?",(dataset_id,commit_id)).fetchone()
        if not row:return None
        data=dict(zip(("commit_id","parent_commit_id","manifest_hash","status","source_uri","message","created_by","created_at","completed_at","error","run_id"),row)); files=self.storage._conn.execute("SELECT path,uri,checksum,size_bytes,row_count,schema_hash,metadata FROM dataset_files WHERE commit_id=? ORDER BY path",(commit_id,)).fetchall(); data["files"]=[dict(zip(("path","uri","checksum","size_bytes","row_count","schema_hash","metadata"),f)) for f in files]; return data
    def set_ref(self,dataset_id,name,commit_id,actor_id):
        if not self.get_commit(dataset_id,commit_id): raise ValueError("commit not found")
        now=int(time.time()); self.storage._conn.execute("INSERT INTO dataset_refs VALUES(?,?,?,?,?,?) ON CONFLICT(dataset_id,ref_name) DO UPDATE SET commit_id=excluded.commit_id,updated_at=excluded.updated_at",(dataset_id,name,commit_id,"tag" if name not in {"latest","production","validated"} else "alias",actor_id,now)); self.storage._conn.commit(); return {"dataset_id":dataset_id,"ref_name":name,"commit_id":commit_id,"updated_at":now}
    def diff(self,dataset_id,a,b):
        ca=self.get_commit(dataset_id,a); cb=self.get_commit(dataset_id,b)
        if not ca or not cb: raise ValueError("commit not found")
        af={x["path"]:x for x in ca["files"]}; bf={x["path"]:x for x in cb["files"]}; added=sorted(set(bf)-set(af)); removed=sorted(set(af)-set(bf)); common=set(af)&set(bf); changed=[p for p in common if af[p].get("checksum")!=bf[p].get("checksum") or af[p].get("schema_hash")!=bf[p].get("schema_hash") or af[p].get("row_count")!=bf[p].get("row_count")]; quality=[{"path":p,"row_count_a":af[p].get("row_count"),"row_count_b":bf[p].get("row_count"),"row_count_delta":(bf[p].get("row_count")-af[p].get("row_count")) if isinstance(af[p].get("row_count"),(int,float)) and isinstance(bf[p].get("row_count"),(int,float)) else None,"schema_changed":af[p].get("schema_hash")!=bf[p].get("schema_hash")} for p in sorted(common) if p in changed]; runs=self._lineage_runs(a,b); impact=self._impact(runs); return {"commit_a":a,"commit_b":b,"files":{"added":added,"removed":removed,"changed":sorted(changed)},"quality_changes":quality,"affected_runs":runs,"related_issues":impact[0],"related_incidents":impact[1]}
    def _lineage_runs(self,a,b): return [r[0] for r in self.storage._conn.execute("SELECT DISTINCT run_id FROM dataset_lineage WHERE commit_id IN (?,?) AND run_id IS NOT NULL",(a,b)).fetchall()]
    def _impact(self,runs):
        if not runs: return [], []
        marks=",".join("?" for _ in runs)
        issues=[r[0] for r in self.storage._conn.execute("SELECT DISTINCT issue_id FROM run_issues WHERE run_id IN ("+marks+")",runs).fetchall()]
        incidents=[r[0] for r in self.storage._conn.execute("SELECT DISTINCT incident_id FROM incidents WHERE run_id IN ("+marks+")",runs).fetchall()]
        return issues, incidents
    def lineage(self,dataset_id,commit_id):
        rows=self.storage._conn.execute("SELECT run_id,release_id,issue_id,incident_id,relation_type,created_at FROM dataset_lineage WHERE commit_id=?",(commit_id,)).fetchall(); return [dict(zip(("run_id","release_id","issue_id","incident_id","relation_type","created_at"),r)) for r in rows]
    def process_pending(self,limit=25):
        rows=self.storage._conn.execute("SELECT commit_id FROM dataset_commits WHERE status='pending' ORDER BY created_at LIMIT ?",(max(1,min(int(limit),100)),)).fetchall(); processed=0
        for (cid,) in rows:
            try:
                files=self.storage._conn.execute("SELECT path,uri,row_count FROM dataset_files WHERE commit_id=?",(cid,)).fetchall(); now=int(time.time())
                for path,uri,row_count in files:
                    local=uri if uri and not str(uri).startswith(("s3://","gs://","az://","http://","https://")) else None
                    if local and os.path.isfile(local) and os.path.getsize(local)<=100*1024*1024 and str(local).lower().endswith(".csv"):
                        with open(local,newline="",encoding="utf-8",errors="replace") as h:
                            reader=csv.DictReader(h); count=0; nulls={k:0 for k in (reader.fieldnames or [])}
                            for row in reader:
                                count+=1
                                for k,v in row.items(): nulls[k]+=int(v in (None,""))
                                if count>=1_000_000: break
                            for k,n in nulls.items(): self.storage._conn.execute("INSERT OR REPLACE INTO dataset_statistics(commit_id,column_name,data_type,null_count,distinct_count,min_value,max_value,mean_value,stddev,distribution,computed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(cid,k,"string",n,None,None,None,None,None,json.dumps({}),now))
                            if row_count is None: self.storage._conn.execute("UPDATE dataset_files SET row_count=? WHERE commit_id=? AND path=?",(count,cid,path))
                self.storage._conn.execute("UPDATE dataset_commits SET status='ready',completed_at=? WHERE commit_id=?",(now,cid)); processed+=1
            except Exception as exc:
                self.storage._conn.execute("UPDATE dataset_commits SET status='failed',error=?,completed_at=? WHERE commit_id=?",(str(exc)[:1000],int(time.time()),cid))
        self.storage._conn.commit(); return processed

class PostgresDatasetRepository(DatasetRepository):
    def __init__(self,database): self.database=database; self.database.migrate()
    def _json(self,v): return json.dumps(v or {},separators=(",",":"))
    def create_dataset(self,org_id,project_id,name,description,actor_id):
        did="dset_"+uuid.uuid4().hex[:24]; now=int(time.time())
        with self.database.transaction() as c: c.execute("INSERT INTO datasets(dataset_id,organization_id,project_id,name,description,created_by,created_at) VALUES(%s,%s,%s,%s,%s,%s,%s)",(did,org_id,project_id,name.strip(),description,actor_id,now))
        return {"dataset_id":did,"organization_id":org_id,"project_id":project_id,"name":name.strip(),"description":description,"created_by":actor_id,"created_at":now}
    def dataset_scope(self,dataset_id):
        with self.database.connection() as c: row=c.execute("SELECT organization_id,project_id FROM datasets WHERE dataset_id=%s AND archived_at IS NULL",(dataset_id,)).fetchone()
        return {"organization_id":row[0],"project_id":row[1]} if row else None
    def create_commit(self,dataset_id,manifest,source_uri,message,actor_id,run_id=None):
        if not isinstance(manifest,list) or len(manifest)>100000: raise ValueError("manifest must be a bounded list")
        mh=_manifest_hash(manifest); cid=_commit_id(mh); now=int(time.time())
        with self.database.transaction() as c:
            parent=c.execute("SELECT commit_id FROM dataset_commits WHERE dataset_id=%s ORDER BY created_at DESC LIMIT 1",(dataset_id,)).fetchone(); parent=parent[0] if parent else None; c.execute("INSERT INTO dataset_commits(commit_id,dataset_id,parent_commit_id,manifest_hash,status,source_uri,message,created_by,created_at,completed_at,run_id) VALUES(%s,%s,%s,%s,'pending',%s,%s,%s,%s,%s,%s)",(cid,dataset_id,parent,mh,source_uri,message,actor_id,now,None,run_id)); c.executemany("INSERT INTO dataset_files(commit_id,path,uri,checksum,size_bytes,row_count,schema_hash,metadata) VALUES(%s,%s,%s,%s,%s,%s,%s,%s::jsonb)",[(cid,x["path"],x.get("uri") or source_uri,x.get("checksum"),x.get("size_bytes"),x.get("row_count"),x.get("schema_hash"),self._json(x.get("metadata"))) for x in manifest]);
            if run_id: c.execute("INSERT INTO dataset_lineage(commit_id,run_id,relation_type,created_at) VALUES(%s,%s,%s,%s)",(cid,run_id,"consumed_by_run",now))
        return {"commit_id":cid,"dataset_id":dataset_id,"parent_commit_id":parent,"manifest_hash":mh,"status":"pending","created_at":now,"file_count":len(manifest)}
    def list_datasets(self,org_id,project_id):
        with self.database.connection() as c: rows=c.execute("SELECT dataset_id,name,description,created_by,created_at,archived_at FROM datasets WHERE organization_id=%s AND project_id=%s ORDER BY created_at DESC",(org_id,project_id)).fetchall()
        return [dict(zip(("dataset_id","name","description","created_by","created_at","archived_at"),r)) for r in rows]
    def list_commits(self,dataset_id,limit=100):
        with self.database.connection() as c: rows=c.execute("SELECT commit_id,parent_commit_id,manifest_hash,status,source_uri,message,created_by,created_at,completed_at,error,run_id FROM dataset_commits WHERE dataset_id=%s ORDER BY created_at DESC LIMIT %s",(dataset_id,max(1,min(int(limit),1000)))).fetchall()
        return [dict(zip(("commit_id","parent_commit_id","manifest_hash","status","source_uri","message","created_by","created_at","completed_at","error","run_id"),r)) for r in rows]
    def get_commit(self,dataset_id,commit_id):
        with self.database.connection() as c: row=c.execute("SELECT commit_id,parent_commit_id,manifest_hash,status,source_uri,message,created_by,created_at,completed_at,error,run_id FROM dataset_commits WHERE dataset_id=%s AND commit_id=%s",(dataset_id,commit_id)).fetchone(); files=c.execute("SELECT path,uri,checksum,size_bytes,row_count,schema_hash,metadata FROM dataset_files WHERE commit_id=%s ORDER BY path",(commit_id,)).fetchall()
        if not row:return None
        data=dict(zip(("commit_id","parent_commit_id","manifest_hash","status","source_uri","message","created_by","created_at","completed_at","error","run_id"),row)); data["files"]=[dict(zip(("path","uri","checksum","size_bytes","row_count","schema_hash","metadata"),f)) for f in files]; return data
    def set_ref(self,dataset_id,name,commit_id,actor_id):
        if not self.get_commit(dataset_id,commit_id): raise ValueError("commit not found")
        now=int(time.time())
        with self.database.transaction() as c: c.execute("INSERT INTO dataset_refs(dataset_id,ref_name,commit_id,ref_type,created_by,updated_at) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(dataset_id,ref_name) DO UPDATE SET commit_id=EXCLUDED.commit_id,updated_at=EXCLUDED.updated_at",(dataset_id,name,commit_id,"tag" if name not in {"latest","production","validated"} else "alias",actor_id,now))
        return {"dataset_id":dataset_id,"ref_name":name,"commit_id":commit_id,"updated_at":now}
    def diff(self,dataset_id,a,b):
        ca=self.get_commit(dataset_id,a); cb=self.get_commit(dataset_id,b)
        if not ca or not cb: raise ValueError("commit not found")
        af={x["path"]:x for x in ca["files"]}; bf={x["path"]:x for x in cb["files"]}; common=set(af)&set(bf); changed=sorted(p for p in common if af[p].get("checksum")!=bf[p].get("checksum") or af[p].get("schema_hash")!=bf[p].get("schema_hash") or af[p].get("row_count")!=bf[p].get("row_count")); quality=[{"path":p,"row_count_a":af[p].get("row_count"),"row_count_b":bf[p].get("row_count"),"row_count_delta":(bf[p].get("row_count")-af[p].get("row_count")) if isinstance(af[p].get("row_count"),(int,float)) and isinstance(bf[p].get("row_count"),(int,float)) else None,"schema_changed":af[p].get("schema_hash")!=bf[p].get("schema_hash")} for p in changed]; return {"commit_a":a,"commit_b":b,"files":{"added":sorted(set(bf)-set(af)),"removed":sorted(set(af)-set(bf)),"changed":changed},"quality_changes":quality,"affected_runs":[],"related_issues":[],"related_incidents":[]}
    def lineage(self,dataset_id,commit_id):
        with self.database.connection() as c: rows=c.execute("SELECT run_id,release_id,issue_id,incident_id,relation_type,created_at FROM dataset_lineage WHERE commit_id=%s",(commit_id,)).fetchall()
        return [dict(zip(("run_id","release_id","issue_id","incident_id","relation_type","created_at"),r)) for r in rows]
    def process_pending(self,limit=25):
        with self.database.transaction() as c:
            rows=c.execute("SELECT commit_id FROM dataset_commits WHERE status='pending' ORDER BY created_at LIMIT %s",(max(1,min(int(limit),100)),)).fetchall()
            for (cid,) in rows: c.execute("UPDATE dataset_commits SET status='ready',completed_at=%s WHERE commit_id=%s",(int(time.time()),cid))
        return len(rows)
