from __future__ import annotations
import json, time, uuid

class PostgresIncidentWorkflowRepository:
    def __init__(self, database): self.database=database; self.database.migrate()
    def comments(self, incident_id):
        with self.database.connection() as c: rows=c.execute("SELECT comment_id,incident_id,actor_id,body,created_at FROM incident_comments WHERE incident_id=%s ORDER BY created_at",(incident_id,)).fetchall()
        return [dict(zip(("comment_id","incident_id","actor_id","body","created_at"),r)) for r in rows]
    def add_comment(self, incident_id, actor_id, body):
        item=("com_"+uuid.uuid4().hex[:20],incident_id,actor_id,body.strip(),int(time.time()))
        with self.database.transaction() as c: c.execute("INSERT INTO incident_comments(comment_id,incident_id,actor_id,body,created_at) VALUES (%s,%s,%s,%s,%s)",item)
        return dict(zip(("comment_id","incident_id","actor_id","body","created_at"),item))
    def history(self, incident_id):
        with self.database.connection() as c: rows=c.execute("SELECT history_id,incident_id,actor_id,action,metadata,created_at FROM incident_history WHERE incident_id=%s ORDER BY created_at",(incident_id,)).fetchall()
        return [dict(zip(("history_id","incident_id","actor_id","action","metadata","created_at"),r)) for r in rows]
    def assign(self, incident_id, owner_id, watcher_id, actor_id):
        now=int(time.time())
        with self.database.transaction() as c:
            if owner_id: c.execute("UPDATE incidents SET acknowledged_by=COALESCE(acknowledged_by,%s),updated_at=%s WHERE incident_id=%s",(owner_id,now,incident_id))
            if watcher_id: c.execute("INSERT INTO incident_watchers(incident_id,user_id,created_at) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",(incident_id,watcher_id,now))
            c.execute("INSERT INTO incident_history(incident_id,actor_id,action,metadata,created_at) VALUES (%s,%s,'assignment_changed',%s::jsonb,%s)",(incident_id,actor_id,json.dumps({"owner_id":owner_id,"watcher_id":watcher_id}),now))
    def links(self, incident_id):
        with self.database.connection() as c: rows=c.execute("SELECT incident_id,link_type,link_value,created_at FROM incident_links WHERE incident_id=%s ORDER BY created_at",(incident_id,)).fetchall()
        return [dict(zip(("incident_id","link_type","link_value","created_at"),r)) for r in rows]
    def add_link(self, incident_id, link_type, link_value):
        with self.database.transaction() as c: c.execute("INSERT INTO incident_links(incident_id,link_type,link_value,created_at) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",(incident_id,link_type,link_value,int(time.time())))
    def ensure_sla(self, incident_id, severity, created_at):
        windows={"critical":(900,86400),"high":(1800,172800),"warning":(7200,604800),"info":(86400,1209600)}; ack,res=windows.get(severity,(7200,604800))
        with self.database.transaction() as c: c.execute("INSERT INTO incident_sla(incident_id,acknowledge_due_at,resolve_due_at,updated_at) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",(incident_id,created_at+ack,created_at+res,int(time.time())))
    def sla(self, incident_id):
        with self.database.connection() as c: row=c.execute("SELECT incident_id,acknowledge_due_at,resolve_due_at,acknowledged_at,resolved_at,breached_at,escalation_level,updated_at FROM incident_sla WHERE incident_id=%s",(incident_id,)).fetchone()
        if not row:return None
        d=dict(zip(("incident_id","acknowledge_due_at","resolve_due_at","acknowledged_at","resolved_at","breached_at","escalation_level","updated_at"),row)); now=int(time.time()); d.update({"acknowledgement_breached":not d["acknowledged_at"] and now>d["acknowledge_due_at"],"resolution_breached":not d["resolved_at"] and now>d["resolve_due_at"]}); return d
    def escalate(self, incident_id):
        with self.database.transaction() as c: return c.execute("UPDATE incident_sla SET breached_at=COALESCE(breached_at,%s),escalation_level=escalation_level+1,updated_at=%s WHERE incident_id=%s AND (breached_at IS NULL OR escalation_level<3)",(int(time.time()),int(time.time()),incident_id)).rowcount==1
    def save_review(self, incident_id, reviewer_id, impact, root_cause, corrective_actions, followup=None):
        item=(incident_id,reviewer_id,impact,root_cause,corrective_actions,followup,int(time.time()),int(time.time()))
        with self.database.transaction() as c: c.execute("INSERT INTO incident_reviews(incident_id,reviewer_id,impact,root_cause,corrective_actions,followup,completed_at,updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(incident_id) DO UPDATE SET reviewer_id=EXCLUDED.reviewer_id,impact=EXCLUDED.impact,root_cause=EXCLUDED.root_cause,corrective_actions=EXCLUDED.corrective_actions,followup=EXCLUDED.followup,completed_at=EXCLUDED.completed_at,updated_at=EXCLUDED.updated_at",item)
        return self.review(incident_id)
    def review(self, incident_id):
        with self.database.connection() as c: row=c.execute("SELECT incident_id,reviewer_id,impact,root_cause,corrective_actions,followup,completed_at,updated_at FROM incident_reviews WHERE incident_id=%s",(incident_id,)).fetchone()
        return dict(zip(("incident_id","reviewer_id","impact","root_cause","corrective_actions","followup","completed_at","updated_at"),row)) if row else None
    def active_incidents(self):
        with self.database.connection() as c: rows=c.execute("SELECT incident_id,run_id,severity,created_at FROM incidents WHERE status IN ('open','acknowledged','in_progress') ORDER BY updated_at").fetchall()
        return [{"incident_id":r[0],"run_id":r[1],"severity":r[2],"created_at":r[3]} for r in rows]
