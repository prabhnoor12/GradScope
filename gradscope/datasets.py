"""Public dataset client and manifest helpers."""
from __future__ import annotations
import hashlib, json, os
from typing import Any, Dict, Iterable, List

def manifest_from_files(files: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    result=[]
    for item in files:
        path=str(item.get("path") or "").replace("\\","/")
        if not path or path.startswith("/") or ".." in path.split("/"): raise ValueError("invalid dataset path")
        result.append({"path":path,"uri":item.get("uri"),"checksum":item.get("checksum"),"size_bytes":item.get("size_bytes"),"row_count":item.get("row_count"),"schema_hash":item.get("schema_hash"),"metadata":item.get("metadata") or {}})
    if len({x["path"] for x in result}) != len(result): raise ValueError("duplicate dataset path")
    return sorted(result,key=lambda x:x["path"])

class DatasetClient:
    def __init__(self, base_url: str, project_dsn: str = "", api_key: str = "", opener=None):
        self.base_url=base_url.rstrip("/"); self.project_dsn=project_dsn; self.api_key=api_key; self.opener=opener
    def _request(self,path,method="GET",body=None):
        import urllib.request
        data=json.dumps(body).encode() if body is not None else None
        headers={"Content-Type":"application/json"}
        if self.api_key: headers["x-gradscope-api-key"]=self.api_key
        req=urllib.request.Request(self.base_url+path,data=data,headers=headers,method=method)
        with (self.opener or urllib.request.urlopen)(req,timeout=10) as response: return json.loads(response.read().decode() or "{}")
    def create(self, org_id, project_id, name, description=""):
        return self._request(f"/datasets/organizations/{org_id}/projects/{project_id}","POST",{"name":name,"description":description})
    def commit(self,dataset_id,manifest,source_uri=None,message=None,run_id=None):
        return self._request(f"/datasets/{dataset_id}/commits","POST",{"manifest":manifest,"source_uri":source_uri,"message":message,"run_id":run_id})
    def commits(self,dataset_id,limit=100): return self._request(f"/datasets/{dataset_id}/commits?limit={int(limit)}")
    def diff(self,dataset_id,commit_a,commit_b): return self._request(f"/datasets/{dataset_id}/diff?commit_a={commit_a}&commit_b={commit_b}")
    def tag(self,dataset_id,ref_name,commit_id): return self._request(f"/datasets/{dataset_id}/refs","POST",{"ref_name":ref_name,"commit_id":commit_id})
    def rollback(self,dataset_id,ref_name,commit_id): return self._request(f"/datasets/{dataset_id}/rollback","POST",{"ref_name":ref_name,"commit_id":commit_id})
