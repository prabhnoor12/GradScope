from __future__ import annotations

class SQLiteSecurityRepository:
    def __init__(self):
        from ..storage import Storage
        Storage.init(); self.storage=Storage
    def create_session(self,*args): return self.storage.create_session(*args)
    def list_sessions(self,user_id=None): return self.storage.list_sessions(user_id)
    def revoke_session(self,session_id): return self.storage.revoke_session(session_id)
    def revoke_sessions_for_user(self,user_id): return self.storage.revoke_sessions_for_user(user_id)
    def get_policy(self,org_id): return self.storage.get_security_policy(org_id)
    def set_policy(self,*args): return self.storage.set_security_policy(*args)
    def list_api_keys(self,owner_id=None): return self.storage.list_api_keys(owner_id)
    def revoke_api_key(self,key_id): return self.storage.revoke_api_key_record(key_id)
    def list_service_keys(self): return self.storage.find_service_keys()
