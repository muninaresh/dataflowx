from fastapi import HTTPException

from engine.mapplet_store import pin


def pin_or_422(conn, ctx, project_id, spec):
    def lookup(name, version):
        row = conn.execute("SELECT v.definition FROM mapplets p JOIN mapplet_versions v ON v.mapplet_id = p.id "
                           "WHERE p.organization_id = %s AND p.project_id = %s AND p.name = %s AND v.version = %s",
                           (ctx.org_id, project_id, name, version)).fetchone()
        return row["definition"] if row else None

    pinned, errors = pin(spec, lookup)
    if errors:
        raise HTTPException(422, {"message": "Mapplet references could not be resolved", "errors": errors})
    return pinned
