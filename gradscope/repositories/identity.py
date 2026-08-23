from __future__ import annotations

import json
import time
from typing import Optional

from ..storage import Storage


class SQLiteIdentityRepository:
    def __getattr__(self, name): return getattr(Storage, name)
    def revoke_api_key(self, key_id): return Storage.revoke_api_key_record(key_id)
    def list_api_keys(self, owner_id=None): return Storage.list_api_keys(owner_id)
    def list_users(self): return Storage.list_users()
    def delete_user(self, user_id): return Storage.delete_user(user_id)
    def ensure_user(self, *args, **kwargs): Storage.ensure_user(*args, **kwargs)
    def insert_user(self, *args, **kwargs): Storage.insert_user(*args, **kwargs)
    def insert_api_key(self, *args, **kwargs): Storage.insert_api_key(*args, **kwargs)
    def find_api_key(self, key_id): Storage.init(); return Storage.find_api_key(key_id)
    def touch_api_key(self, key_id): Storage.touch_api_key(key_id)
    def find_user_keys(self): Storage.init(); return Storage.find_user_keys()
    def find_service_keys(self): Storage.init(); return Storage.find_service_keys()
    def insert_service_account(self, *args, **kwargs): Storage.insert_service_account(*args, **kwargs)
    def revoke_owner_api_keys(self, user_id): Storage.revoke_owner_api_keys(user_id)
    def update_user_key(self, user_id, key_hash): return Storage.update_user_key(user_id, key_hash)
    def append_audit_event(self, *args, **kwargs): return Storage.append_audit_event(*args, **kwargs)


class PostgresIdentityRepository:
    def __init__(self, database):
        self.database = database
        self.database.migrate()

    def ensure_user(self, user_id, username, api_key_hash, role="viewer"):
        with self.database.transaction() as conn:
            conn.execute("INSERT INTO users(user_id, username, role, api_key_hash, created_at) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (user_id) DO UPDATE SET api_key_hash=EXCLUDED.api_key_hash, role=EXCLUDED.role", (user_id, username, role, api_key_hash, int(time.time())))

    def insert_user(self, user_id, username, api_key_hash, role="viewer"):
        with self.database.transaction() as conn:
            conn.execute("INSERT INTO users(user_id, username, role, api_key_hash, created_at) VALUES (%s,%s,%s,%s,%s)", (user_id, username, role, api_key_hash, int(time.time())))

    def insert_api_key(self, key_id, owner_id, name, key_type, key_hash, scopes, organization_id=None, expires_at=None, created_by=None, allowed_ips=None):
        with self.database.transaction() as conn:
            db_owner = None if key_type == "service" else owner_id
            conn.execute("INSERT INTO api_keys(key_id, owner_id, name, key_type, key_hash, scopes, organization_id, created_at, expires_at, created_by, allowed_ips) VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s)", (key_id, db_owner, name, key_type, key_hash, scopes or "[]", organization_id, int(time.time()), expires_at, created_by, allowed_ips))

    def find_api_key(self, key_id):
        with self.database.connection() as conn:
            return conn.execute("SELECT k.key_id,k.owner_id,k.name,k.key_type,k.key_hash,k.scopes,k.organization_id,k.expires_at,k.revoked_at,k.allowed_ips,u.username,u.role FROM api_keys k LEFT JOIN users u ON u.user_id=k.owner_id WHERE k.key_id=%s", (key_id,)).fetchone()

    def touch_api_key(self, key_id):
        with self.database.transaction() as conn:
            conn.execute("UPDATE api_keys SET last_used_at=%s WHERE key_id=%s", (int(time.time()), key_id))

    def find_user_keys(self):
        with self.database.connection() as conn:
            return conn.execute("SELECT user_id,username,role,api_key_hash FROM users ORDER BY created_at").fetchall()

    def find_service_keys(self):
        with self.database.connection() as conn:
            return conn.execute("SELECT service_id,name,key_hash,scopes,org_id,expires_at,revoked_at FROM service_accounts").fetchall()

    def insert_service_account(self, service_id, name, key_hash, scopes, org_id=None, expires_at=None):
        with self.database.transaction() as conn:
            conn.execute("INSERT INTO service_accounts(service_id,name,key_hash,scopes,org_id,created_at,expires_at) VALUES (%s,%s,%s,%s::jsonb,%s,%s,%s)", (service_id,name,key_hash,scopes or "[]",org_id,int(time.time()),expires_at))

    def revoke_owner_api_keys(self, user_id):
        with self.database.transaction() as conn:
            conn.execute("UPDATE api_keys SET revoked_at=%s WHERE owner_id=%s AND revoked_at IS NULL", (int(time.time()), user_id))

    def update_user_key(self, user_id, key_hash):
        with self.database.transaction() as conn:
            cur = conn.execute("UPDATE users SET api_key_hash=%s WHERE user_id=%s", (key_hash,user_id))
            return cur.rowcount > 0

    def append_audit_event(self, actor_id, action, resource_type=None, resource_id=None,
                           organization_id=None, metadata=None, ip_address=None, user_agent=None):
        with self.database.transaction() as conn:
            row = conn.execute(
                "INSERT INTO audit_events(actor_id,action,resource_type,resource_id,organization_id,metadata,ip_address,user_agent,created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s,%s,%s) RETURNING event_id",
                (actor_id, action, resource_type, resource_id, organization_id,
                 json.dumps(metadata or {}, separators=(",", ":")), ip_address, user_agent, int(time.time())),
            ).fetchone()
            return row[0]

    def list_users(self):
        with self.database.connection() as c: return c.execute("SELECT user_id,username,role,created_at FROM users ORDER BY created_at").fetchall()
    def list_api_keys(self, owner_id=None):
        with self.database.connection() as c:
            q="SELECT key_id,owner_id,name,key_type,scopes,organization_id,created_at,last_used_at,expires_at,revoked_at,created_by FROM api_keys"; args=()
            if owner_id: q+=" WHERE owner_id=%s"; args=(owner_id,)
            return c.execute(q+" ORDER BY created_at DESC",args).fetchall()
    def revoke_api_key(self,key_id):
        with self.database.transaction() as c: return c.execute("UPDATE api_keys SET revoked_at=%s WHERE key_id=%s AND revoked_at IS NULL",(int(time.time()),key_id)).rowcount==1
    def delete_user(self,user_id):
        with self.database.transaction() as c: return c.execute("DELETE FROM users WHERE user_id=%s",(user_id,)).rowcount==1
