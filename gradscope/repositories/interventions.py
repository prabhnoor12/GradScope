class SQLiteInterventionRepository:
    def __init__(self):
        from ..storage import Storage
        Storage.init(); self.storage=Storage
    def create(self,*args): return self.storage.create_intervention(*args)
    def get(self,intervention_id): return self.storage.get_intervention(intervention_id)
    def list(self,run_id): return self.storage.list_interventions(run_id)
    def complete(self,*args): return self.storage.complete_intervention(*args)
