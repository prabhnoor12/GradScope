class SQLiteOrganizationRepository:
    def __init__(self):
        from ..storage import Storage
        Storage.init(); self.storage=Storage
    def list(self,*args,**kwargs): return self.storage.list_organizations(*args,**kwargs)
    def create(self,*args,**kwargs): return self.storage.create_organization(*args,**kwargs)
    def teams(self,*args,**kwargs): return self.storage.list_teams(*args,**kwargs)
    def projects(self,*args,**kwargs): return self.storage.list_projects(*args,**kwargs)
    def memberships(self,*args,**kwargs): return self.storage.list_memberships(*args,**kwargs)
    def add_membership(self,*args,**kwargs): return self.storage.add_membership(*args,**kwargs)
    def set_membership_status(self,*args,**kwargs): return self.storage.set_membership_status(*args,**kwargs)
