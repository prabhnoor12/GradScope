from __future__ import annotations

import time

from ..storage import Storage


class SQLiteTenantRepository:
    def __getattr__(self, name):
        method = getattr(Storage, name)
        return method


class PostgresTenantRepository:
    def __init__(self, database):
        self.database = database
        self.database.migrate()

    def scope_exists(self, org_id, team_id, project_id):
        if not any((org_id, team_id, project_id)): return True
        with self.database.connection() as c:
            if org_id and not c.execute("SELECT 1 FROM organizations WHERE org_id=%s AND status='active'", (org_id,)).fetchone(): return False
            if team_id and not c.execute("SELECT 1 FROM teams WHERE team_id=%s AND org_id=%s", (team_id, org_id)).fetchone(): return False
            if project_id and not c.execute("SELECT 1 FROM projects WHERE project_id=%s AND org_id=%s", (project_id, org_id)).fetchone(): return False
            return True

    def membership_role(self, user_id, org_id, team_id=None, project_id=None):
        with self.database.connection() as c:
            row = c.execute("SELECT role FROM memberships WHERE user_id=%s AND org_id=%s AND status='active' AND ((team_id IS NULL AND %s IS NULL) OR team_id=%s OR team_id IS NULL) AND ((project_id IS NULL AND %s IS NULL) OR project_id=%s OR project_id IS NULL) ORDER BY project_id NULLS LAST, team_id NULLS LAST LIMIT 1", (user_id, org_id, team_id, team_id, project_id, project_id)).fetchone()
            return row[0] if row else None

    def user_can_access_scope(self, user_id, org_id, team_id, project_id):
        if not org_id: return False
        return self.membership_role(user_id, org_id, team_id, project_id) is not None

    def create_organization(self, org_id, name, slug, owner_id=None):
        with self.database.transaction() as c:
            c.execute("INSERT INTO organizations(org_id,name,slug,created_at,owner_id) VALUES (%s,%s,%s,%s,%s)", (org_id,name,slug,int(time.time()),owner_id))

    def list_organizations(self):
        with self.database.connection() as c: return c.execute("SELECT org_id,name,slug,created_at FROM organizations WHERE status='active' ORDER BY created_at").fetchall()

    def list_organizations_for_user(self, user_id):
        with self.database.connection() as c: return c.execute("SELECT o.org_id,o.name,o.slug,o.created_at FROM organizations o JOIN memberships m ON m.org_id=o.org_id WHERE m.user_id=%s AND m.status='active' AND o.status='active' ORDER BY o.created_at", (user_id,)).fetchall()

    def create_team(self, team_id, org_id, name, slug):
        with self.database.transaction() as c: c.execute("INSERT INTO teams(team_id,org_id,name,slug,created_at) VALUES (%s,%s,%s,%s,%s)", (team_id,org_id,name,slug,int(time.time())))

    def list_teams(self, org_id):
        with self.database.connection() as c: return c.execute("SELECT team_id,org_id,name,slug,created_at FROM teams WHERE org_id=%s ORDER BY created_at", (org_id,)).fetchall()

    def create_project(self, project_id, org_id, team_id, name, slug):
        with self.database.transaction() as c: c.execute("INSERT INTO projects(project_id,org_id,team_id,name,slug,created_at) VALUES (%s,%s,%s,%s,%s,%s)", (project_id,org_id,team_id,name,slug,int(time.time())))

    def list_projects(self, org_id):
        with self.database.connection() as c: return c.execute("SELECT project_id,org_id,team_id,name,slug,created_at FROM projects WHERE org_id=%s ORDER BY created_at", (org_id,)).fetchall()

    def add_membership(self, user_id, org_id, role="viewer", team_id=None, project_id=None, status="active", invited_by=None):
        with self.database.transaction() as c:
            updated = c.execute("UPDATE memberships SET role=%s,status=%s,invited_by=%s WHERE user_id=%s AND org_id=%s AND ((team_id IS NULL AND %s IS NULL) OR team_id=%s) AND ((project_id IS NULL AND %s IS NULL) OR project_id=%s)", (role,status,invited_by,user_id,org_id,team_id,team_id,project_id,project_id)).rowcount
            if not updated:
                c.execute("INSERT INTO memberships(user_id,org_id,team_id,project_id,role,created_at,status,invited_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", (user_id,org_id,team_id,project_id,role,int(time.time()),status,invited_by))

    def set_membership_status(self, user_id, org_id, status, team_id=None, project_id=None, expected_status=None):
        sql = "UPDATE memberships SET status=%s WHERE user_id=%s AND org_id=%s AND status=COALESCE(%s,status) AND ((team_id IS NULL AND %s IS NULL) OR team_id=%s) AND ((project_id IS NULL AND %s IS NULL) OR project_id=%s)"
        with self.database.transaction() as c: return c.execute(sql, (status,user_id,org_id,expected_status,team_id,team_id,project_id,project_id)).rowcount > 0

    def list_memberships(self, user_id=None, org_id=None):
        sql="SELECT user_id,org_id,team_id,project_id,role,created_at FROM memberships WHERE status='active'"; args=[]
        if user_id: sql += " AND user_id=%s"; args.append(user_id)
        if org_id: sql += " AND org_id=%s"; args.append(org_id)
        with self.database.connection() as c: return c.execute(sql+" ORDER BY created_at", args).fetchall()

    def create_invitation(self, *args, **kwargs):
        invitation_id, organization_id, email, role, token_hash, expires_at, invited_by = args[:7]
        team_id = args[7] if len(args)>7 else kwargs.get("team_id"); project_id = args[8] if len(args)>8 else kwargs.get("project_id")
        with self.database.transaction() as c: c.execute("INSERT INTO invitations(invitation_id,organization_id,email,role,team_id,project_id,token_hash,expires_at,invited_by,created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (invitation_id,organization_id,email,role,team_id,project_id,token_hash,expires_at,invited_by,int(time.time())))

    def find_invitation_by_token_hash(self, token_hash):
        with self.database.connection() as c: return c.execute("SELECT invitation_id,organization_id,email,role,team_id,project_id,expires_at,accepted_at,revoked_at,invited_by FROM invitations WHERE token_hash=%s", (token_hash,)).fetchone()

    def accept_invitation(self, invitation_id):
        with self.database.transaction() as c:
            row=c.execute("UPDATE invitations SET accepted_at=%s WHERE invitation_id=%s AND accepted_at IS NULL AND revoked_at IS NULL AND expires_at>%s RETURNING organization_id,email,role,team_id,project_id,expires_at,accepted_at,revoked_at,invited_by", (int(time.time()),invitation_id,int(time.time()))).fetchone()
            if not row: return None
            return {"organization_id":row[0],"email":row[1],"role":row[2],"team_id":row[3],"project_id":row[4],"invited_by":row[8]}

    def revoke_invitation(self, invitation_id):
        with self.database.transaction() as c: return c.execute("UPDATE invitations SET revoked_at=%s WHERE invitation_id=%s AND revoked_at IS NULL AND accepted_at IS NULL", (int(time.time()),invitation_id)).rowcount > 0
