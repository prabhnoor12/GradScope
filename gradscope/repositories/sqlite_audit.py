class SQLiteAuditRepository:
    def __init__(self):
        from ..storage import Storage
        Storage.init(); self.storage=Storage
    def append(self,*args,**kwargs): return self.storage.append_audit_event(*args,**kwargs)
    def list(self,*args,**kwargs): return self.storage.list_audit_events(*args,**kwargs)
