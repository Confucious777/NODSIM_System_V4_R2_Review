"""Read direct project references for a registered model version."""

from .store import Fault


REFERENCE_QUERIES = {
    'children': '''SELECT id,name,created_at,json_extract(body,'$.version') AS version
                   FROM objects WHERE project_id=? AND category='models' AND json_extract(body,'$.parent_id')=?''',
    'jobs': '''SELECT id,engine_id,operation,status,created_at
               FROM jobs WHERE project_id=? AND model_id=?''',
    'configurations': '''SELECT id,name,created_at,json_extract(body,'$.module') AS kind,'project' AS registry
                         FROM objects WHERE project_id=? AND category='configs' AND json_extract(body,'$.model_id')=?
                         UNION ALL
                         SELECT id,json_extract(payload,'$.name') AS name,created_at,kind,'snapshot' AS registry
                         FROM v2_configs WHERE project_id=? AND json_extract(payload,'$.model_id')=?''',
    'scenarios': '''SELECT id,name,created_at,json_extract(body,'$.version') AS version
                    FROM objects WHERE project_id=? AND category='scenarios' AND json_extract(body,'$.model_id')=?''',
    'artifacts': '''SELECT id,job_id,role,sha256,size_bytes,created_at
                    FROM artifacts WHERE project_id=? AND model_id=?''',
}


def model_references(store, model_id, query):
    project = query.get('project_id', 'yingmai')
    model = store.obj(model_id, 'models', project)
    try:
        offset, limit = int(query.get('offset', 0)), int(query.get('limit', 25))
        if not 0 <= offset < 2**31 or not 1 <= limit <= 100:
            raise ValueError()
    except (ValueError, TypeError) as error:
        raise Fault(422, 'MODEL_REFERENCES', '引用分页范围无效') from error
    groups = {}
    with store.db() as conn:
        conn.execute('BEGIN')
        for group, statement in REFERENCE_QUERIES.items():
            args = (project, model_id) * (2 if group == 'configurations' else 1)
            count = conn.execute(f'SELECT COUNT(*) FROM ({statement})', args).fetchone()[0]
            rows = conn.execute(f'{statement} ORDER BY created_at DESC,id LIMIT ? OFFSET ?',
                                (*args, limit, offset))
            groups[group] = {'total': count, 'items': [dict(row) for row in rows]}
        source_job = conn.execute('''SELECT id,model_id,engine_id,operation,status FROM jobs
                                     WHERE project_id=? AND id=?''', (project, model.get('source_job_id'))).fetchone()
    return {'model_id': model_id, 'project_id': project, 'parent_model_id': model.get('parent_id'),
            'source_job': dict(source_job) if source_job else None, 'groups': groups,
            'offset': offset, 'limit': limit}
