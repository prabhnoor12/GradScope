from .identity import SQLiteIdentityRepository

class SQLiteIdentityDomainRepository(SQLiteIdentityRepository):
    """Named identity boundary for users, API keys, and service accounts."""
    pass
