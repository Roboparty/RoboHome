"""032: a coffee table keeps legroom to the sofa's actual outline, not only a centre distance (production queue_000106)."""
import joint_layout as joint

L_SOFA = dict(entity_id='sofa', room_id='living', role='sofa', category='sofa', center_xy_m=[2.81035, 12.63054], yaw_deg=0.0,
              uniform_scale=1.0, dimensions_m=[2.8737, 2.0042, 0.9353], canonical_front_axis='-Y',
              source_visual_footprint_polygon_xy_m=[
                  [-1.29905, -0.16793], [-1.23303, -1.09841], [-1.20404, -1.12972], [-0.28212, -1.12972],
                  [-0.26762, -1.12553], [1.55884, -0.19531], [1.57465, -0.16793], [1.57465, 0.83232],
                  [1.54304, 0.86393], [-1.26744, 0.86393], [-1.29905, 0.83232]])
TABLE_POLYGON = [[-0.8, -0.4], [0.8, -0.4], [0.8, 0.4], [-0.8, 0.4]]
RELATIONS = [dict(kind='distance', subject='coffee_table', object='sofa', minimum_m=1.4, maximum_m=1.6),
             dict(kind='in_front_of', subject='coffee_table', object='sofa', source='living_function')]


def _table(center, **extra):
    table = dict(entity_id='coffee_table', room_id='living', role='coffee_table', category='coffee_table',
                 center_xy_m=list(center), yaw_deg=0.0, dimensions_m=[1.6, 0.8, 0.46], canonical_front_axis='+Y',
                 source_visual_footprint_polygon_xy_m=TABLE_POLYGON)
    table.update(extra)
    return table


def _errors(sofa, table):
    return joint.relation_errors({'sofa': sofa, 'coffee_table': table}, RELATIONS)


def test_q106_table_against_the_chaise_is_rejected():
    # Production pose: centre distance 1.60 m passes, but the table is 0.07 m from the chaise.
    table = _table([2.81035, 11.03054])
    assert joint.footprint_rect_clearance(L_SOFA, joint.bounds(table)) < 0.10
    assert any(e['relation']['kind'] == 'in_front_of' for e in _errors(L_SOFA, table))


def test_table_with_legroom_in_front_of_the_main_seat_is_accepted():
    table = _table([3.38, 10.68])   # deep sofa: legroom band to the outline replaces the 1.4-1.6 m centre band
    assert joint.footprint_rect_clearance(L_SOFA, joint.bounds(table)) >= joint.COFFEE_SOFA_MIN_CLEARANCE_M
    assert _errors(L_SOFA, table) == []


def test_straight_sofa_layout_is_unchanged():
    sofa = dict(entity_id='sofa', room_id='living', role='sofa', category='sofa', center_xy_m=[2.0, 4.0], yaw_deg=0.0,
                dimensions_m=[2.2, 0.9, 0.85], canonical_front_axis='-Y')
    table = _table([2.0, 2.5], source_visual_footprint_polygon_xy_m=None)
    assert _errors(sofa, table) == []   # 1.5 m centre distance -> about 0.65 m legroom


def test_overlap_reports_zero_clearance():
    table = _table([2.81035, 12.3])
    assert joint.footprint_rect_clearance(L_SOFA, joint.bounds(table)) == 0.
