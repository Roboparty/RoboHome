import sys
p=sys.argv[1]; s=open(p).read()
def rep(old,new,count=1):
    global s
    assert s.count(old)==count,(old[:60],s.count(old)); s=s.replace(old,new)
rep("ARTICULATION_MIN_AGREEMENT = 1.      # share of matched URDFs agreeing on the axis\n",
"""ARTICULATION_MIN_AGREEMENT = 1.      # share of matched URDFs agreeing on the axis
AUTHORED_KIND = 'authored_source_front'
AUTHORED_SCHEMA = 'rhg.functional_front_evidence.authored.v1'
AUTHORED_KEY = 'authored_front_certificate'
AUTHORED_TABLE_KEY = 'authored_front_table'
NONVISUAL_KINDS = {ARTICULATION_KIND: (ARTICULATION_SCHEMA, ARTICULATION_KEY),
                   AUTHORED_KIND: (AUTHORED_SCHEMA, AUTHORED_KEY)}


def authored_axis(matrix, up, front):
    \"\"\"Rotate the dataset-authored up/front vectors into the canonical frame and return the horizontal front axis.\"\"\"
    rotation = [[matrix[0], matrix[1], matrix[2]], [matrix[4], matrix[5], matrix[6]], [matrix[8], matrix[9], matrix[10]]]
    def rotate(vector):
        return [sum(rotation[i][j] * vector[j] for j in range(3)) for i in range(3)]
    for vector in (up, front):
        if (not isinstance(vector, list) or len(vector) != 3
                or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) for x in vector)):
            raise ValueError('functional_front_authored_vector_invalid')
    canonical_up, canonical_front = rotate(up), rotate(front)
    if canonical_up[2] < .98:
        raise ValueError('functional_front_authored_up_not_canonical_z')
    if abs(canonical_front[2]) > .1:
        raise ValueError('functional_front_authored_front_not_horizontal')
    index = 0 if abs(canonical_front[0]) >= abs(canonical_front[1]) else 1
    if abs(canonical_front[index]) < .9:
        raise ValueError('functional_front_authored_front_not_axis_aligned')
    return ('+' if canonical_front[index] > 0 else '-') + 'XY'[index]


def validate_authored_certificate(row, certificate, axis, matrix):
    \"\"\"Dataset-authored front (objects.csv up/front), re-derived here; never visual and never verified.\"\"\"
    if certificate.get('evidence_kind') != AUTHORED_KIND or certificate.get('review_status') != 'inferred':
        raise ValueError('functional_front_authored_certificate_unqualified')
    authored = certificate.get('authored')
    if not isinstance(authored, dict):
        raise ValueError('functional_front_authored_record_missing')
    table = row['evidence_registry'].get(AUTHORED_TABLE_KEY)
    if (not table or table.get('kind') != 'source_authored_front_table'
            or table.get('sha256') != authored.get('table_sha256')):
        raise ValueError('functional_front_authored_table_evidence_mismatch')
    if authored.get('row_id') != str(row['asset_id']).rsplit('/', 1)[-1]:
        raise ValueError('functional_front_authored_row_identity_mismatch')
    if authored_axis(matrix, authored.get('up'), authored.get('front')) != axis:
        raise ValueError('functional_front_authored_axis_mismatch')
""")
rep("""    articulation = isinstance(front,dict) and front.get('evidence_kind') == ARTICULATION_KIND
    if not key:
        if articulation:
            raise ValueError('functional_front_articulation_certificate_required')""",
"""    kind = front.get('evidence_kind') if isinstance(front,dict) else None
    articulation = kind in NONVISUAL_KINDS
    if not key:
        if articulation:
            raise ValueError('functional_front_articulation_certificate_required')""")
rep("""    expected = {'schema':ARTICULATION_SCHEMA if articulation else 'rhg.functional_front_evidence.v1', 'record_id':row['record_id'],""",
"""    expected = {'schema':NONVISUAL_KINDS[kind][0] if articulation else 'rhg.functional_front_evidence.v1', 'record_id':row['record_id'],""")
rep("""    if articulation:
        validate_articulation_certificate(row, certificate, axis)
""","""    if kind == ARTICULATION_KIND:
        validate_articulation_certificate(row, certificate, axis)
    elif kind == AUTHORED_KIND:
        validate_authored_certificate(row, certificate, axis, transform['matrix_row_major'])
""")
rep("""    articulation = isinstance(raw,dict) and raw.get('evidence_kind') == ARTICULATION_KIND""",
"""    kind = raw.get('evidence_kind') if isinstance(raw,dict) else None
    articulation = kind in NONVISUAL_KINDS""")
rep("""        if (front.get('axis_frame') != ARTICULATION_FRAME or front.get('certificate') != ARTICULATION_KEY
                or ARTICULATION_KEY not in field['evidence']):""",
"""        if (front.get('axis_frame') != ARTICULATION_FRAME or front.get('certificate') != NONVISUAL_KINDS[kind][1]
                or NONVISUAL_KINDS[kind][1] not in field['evidence']):""")
open(p,"w").write(s); print("patched ok")
