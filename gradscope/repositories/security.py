from __future__ import annotations
import hashlib, ipaddress, json, time

class PostgresSecurityRepository:
    def __init__(self, database): self.database=database; self.database.migrate()
    def create_session(self, session_id, token, user_id, ip_address, user_agent, expires_at):
        digest=hashlib.sha256(token.encode()).hexdigest()
        with self.database.transaction() as c: c.execute("INSERT INTO sessions(session_id,user_id,token_hash,ip_address,user_agent,created_at,expires_at) VALUES (%s,%s,%s,%s,%s,%s,%s)",(session_id,user_id,digest,ip_address,user_agent,int(time.time()),expires_at))
    def get_session(self, session_id, token):
        digest=hashlib.sha256(token.encode()).hexdigest()
        with self.database.connection() as c: row=c.execute("SELECT user_id,expires_at,revoked_at FROM sessions WHERE session_id=%s AND token_hash=%s",(session_id,digest)).fetchone()
        return row if row and not row[2] and row[1] > int(time.time()) else None
    def list_sessions(self, user_id=None):
        with self.database.connection() as c:
            q="SELECT session_id,user_id,ip_address,user_agent,created_at,expires_at,revoked_at FROM sessions"; args=()
            if user_id: q += " WHERE user_id=%s"; args=(user_id,)
            return [dict(zip(("session_id","user_id","ip_address","user_agent","created_at","expires_at","revoked_at"),r)) for r in c.execute(q+" ORDER BY created_at DESC",args)]
    def revoke_session(self, session_id):
        with self.database.transaction() as c: return c.execute("UPDATE sessions SET revoked_at=%s WHERE session_id=%s AND revoked_at IS NULL",(int(time.time()),session_id)).rowcount == 1
    def policy(self, org_id):
        with self.database.connection() as c: row=c.execute("SELECT retention_days,encryption_mode,allowed_ips FROM security_policies WHERE organization_id=%s",(org_id,)).fetchone()
        return {"retention_days":row[0],"encryption_mode":row[1],"allowed_ips":row[2] or []} if row else {"retention_days":365,"encryption_mode":"managed","allowed_ips":[]}
    def user_ip_allowed(self, user_id, client_ip):
        with self.database.connection() as c: orgs=[r[0] for r in c.execute("SELECT org_id FROM memberships WHERE user_id=%s AND status IN ('active','accepted')",(user_id,))]
        try: address=ipaddress.ip_address(client_ip)
        except ValueError: return False
        for org in orgs:
            for network in self.policy(org)["allowed_ips"]:
                try:
                    if address in ipaddress.ip_network(network, strict=False): return True
                except ValueError: continue
        return not any(self.policy(org)["allowed_ips"] for org in orgs)

    def get_policy(self, org_id): return {"organization_id":org_id, **self.policy(org_id)}
    def set_policy(self, org_id, retention_days, encryption_mode, allowed_ips, actor_id):
        with self.database.transaction() as c:
            c.execute("INSERT INTO security_policies(organization_id,retention_days,encryption_mode,allowed_ips,updated_by,updated_at) VALUES (%s,%s,%s,%s::jsonb,%s,%s) ON CONFLICT(organization_id) DO UPDATE SET retention_days=EXCLUDED.retention_days,encryption_mode=EXCLUDED.encryption_mode,allowed_ips=EXCLUDED.allowed_ips,updated_by=EXCLUDED.updated_by,updated_at=EXCLUDED.updated_at",(org_id,retention_days,encryption_mode,json.dumps(allowed_ips),actor_id,int(time.time())))
        return self.get_policy(org_id)
    def list_policies(self):
        with self.database.connection() as c: rows=c.execute("SELECT organization_id,retention_days,encryption_mode,allowed_ips,updated_by,updated_at FROM security_policies ORDER BY organization_id").fetchall()
        return [dict(zip(("organization_id","retention_days","encryption_mode","allowed_ips","updated_by","updated_at"),r)) for r in rows]
