"""Install generated leaves and three discrete, coaxial split hinges."""
import math
import json


class DoorInstallationFailure(ValueError):
    def __init__(self, evidence):
        self.evidence = evidence
        super().__init__('No collision-free door installation: '+json.dumps(evidence, sort_keys=True))


def _box(world, radial, normal, vertical):
    vertices = [world(r, n, z) for z in vertical for n in normal for r in radial]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4),
             (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    return vertices, faces


def _barrel(world, inner, outer, bottom, top):
    count = 32
    vertices = []; faces = []
    if inner == 0:
        for z in (bottom, top):
            vertices.extend(world(outer*math.cos(i*math.tau/count),
                                  outer*math.sin(i*math.tau/count), z) for i in range(count))
        faces.extend([(tuple(reversed(range(count)))), tuple(range(count, 2*count))])
        for i in range(count):
            j = (i+1) % count
            faces.append((i, j, count+j, count+i))
    else:
        for z in (bottom, top):
            for radius in (inner, outer):
                vertices.extend(world(radius*math.cos(i*math.tau/count),
                                      radius*math.sin(i*math.tau/count), z) for i in range(count))
        for i in range(count):
            j = (i+1) % count
            faces.extend([(i, 2*count+i, 2*count+j, j),
                          (count+i, count+j, 3*count+j, 3*count+i),
                          (i, j, count+j, count+i),
                          (2*count+i, 3*count+i, 3*count+j, 2*count+j)])
    return vertices, faces


def _joined(*parts):
    vertices = []; faces = []
    for points, polygons in parts:
        offset = len(vertices)
        vertices.extend(points)
        faces.extend(tuple(offset+i for i in face) for face in polygons)
    return vertices, faces


def _geometry(bpy, obj, geometry):
    import bmesh
    vertices, faces = geometry
    inverse = obj.matrix_world.inverted()
    mesh = bpy.data.meshes.new(obj.name+'__installed')
    mesh.from_pydata([inverse@point for point in vertices], [], faces)
    for material in obj.data.materials:
        mesh.materials.append(material)
    bm = bmesh.new(); bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh); bm.free(); mesh.update()
    obj.data = mesh


def _extrusion(world, profile, bottom, top):
    count = len(profile)
    points = [world(r, n, z) for z in (bottom, top) for r, n in profile]
    faces = [tuple(reversed(range(count))), tuple(range(count, 2*count))]
    faces.extend((i, (i+1) % count, (i+1) % count+count, i+count) for i in range(count))
    return points, faces


def _frame(bpy, did, origin, closed, opened, width, front, back, ceiling, materials, head_top=None):
    from mathutils import Vector
    def world(r, n, z):
        return origin+closed*r+opened*n+Vector((0., 0., z))
    # A 2mm steel liner leaves 3mm side clearance for the swept corner of
    # the unchanged 45mm leaf; the wall-facing flanges are 4mm thick.
    profile = [(-.060, -back-.005), (.003, -back-.005), (.003, front+.005),
               (-.060, front+.005), (-.060, front+.001), (.001, front+.001),
               (.001, -back-.001), (-.060, -back-.001)]
    parts = [
        _extrusion(world, profile, .001, ceiling-.005),
        _extrusion(lambda r,n,z:world(width-r,n,z), profile, .001, ceiling-.005),
        _box(world, (.001, width-.001), (-back-.005, front+.005), (ceiling-.005, (head_top or ceiling)-.001))]
    objects = []
    for role, geometry in zip(('authored_hinge_jamb', 'authored_strike_jamb', 'head'), parts):
        name = 'door_frame__'+did+'__'+role
        if bpy.data.objects.get(name):
            raise ValueError('Door frame already authored '+did)
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        bpy.context.scene.collection.objects.link(obj)
        for material in materials:
            obj.data.materials.append(material)
        _geometry(bpy, obj, geometry)
        obj['portal_id'] = did; obj['kind'] = 'solid_generated_metal_door_frame_v1'
        obj['frame_role'] = {'authored_hinge_jamb':'hinge_jamb', 'authored_strike_jamb':'strike_jamb', 'head':'head'}[role]
        obj['frame_wall_installation_gap_m'] = .001
        objects.append(obj)
    return objects


def _opening(bpy, door, pivot, opened, plan=None):
    axis = 0 if door['wall_orientation'] == 'H' else 1
    normal = 1-axis
    low, high = sorted(map(float, door['door_interval_m']))
    if plan and plan.get('rooms') and door.get('room_ids'):
        from doorway_projection import measure_connection
        measured = measure_connection(bpy, plan, door)
        if not measured['passed']:
            raise ValueError('Doorway projection is not clear through actual connection depth: '+str(measured))
        depth_low, depth_high = measured['normal_interval_m']
        jambs = []; points = []
        for obj in bpy.context.scene.objects:
            if obj.type != 'MESH' or not obj.name.startswith('wall__'):
                continue
            edge_points = [obj.matrix_world@v.co for v in obj.data.vertices]
            edge_points = [p for p in edge_points if -.0001 <= p.z <= .5 and
                           depth_low-.001 <= p[normal] <= depth_high+.001 and
                           min(abs(p[axis]-low), abs(p[axis]-high)) < .00001]
            if edge_points:
                jambs.append(obj.name); points.extend(edge_points)
        if not points or not all(any(abs(p[axis]-edge) < .00001 for p in points) for edge in (low,high)):
            raise ValueError('Missing actual connected wall jamb vertices for '+door['door_id'])
        face = max((p-pivot).dot(opened) for p in points)
        return low, high, face, sorted(jambs)
    left = []; right = []
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH' or not obj.name.startswith('wall__'):
            continue
        points = [obj.matrix_world@v.co for v in obj.data.vertices]
        if not points:
            continue
        lo = [min(p[i] for p in points) for i in range(3)]
        hi = [max(p[i] for p in points) for i in range(3)]
        if not (lo[2] < .5 < hi[2] and lo[normal]-.0001 <= pivot[normal] <= hi[normal]+.0001):
            continue
        if abs(hi[axis]-low) < .001:
            left.append((obj.name, hi[axis], points))
        if abs(lo[axis]-high) < .001:
            right.append((obj.name, lo[axis], points))
    if not left or not right:
        raise ValueError('Missing measured wall jambs for '+door['door_id'])
    face = max((p-pivot).dot(opened) for _, _, points in left+right for p in points)
    return max(item[1] for item in left), min(item[1] for item in right), face, sorted({item[0] for item in left+right})


def _swing_room(plan, door, opened):
    from mathutils import Vector
    rooms = plan.get('rooms', [])
    if not rooms or not door.get('room_ids'):
        return 'unspecified_in_plan'
    axis = 0 if door['wall_orientation'] == 'H' else 1
    center = Vector((0., 0., 0.)); center[axis] = sum(door['door_interval_m'])/2
    center[1-axis] = float(door['wall_line_m'])
    probe = center+opened*max(float(door['door_width_m'])/2, float(plan.get('wall_thickness_m', .2))/2+.2)
    for room in rooms:
        x0,y0,x1,y1 = room['bounds_m']
        if room['room_id'] in door['room_ids'] and x0 <= probe.x <= x1 and y0 <= probe.y <= y1:
            return room['room_id']
    if 'exterior' in door['room_ids'] or door.get('exterior'):
        if not any(r['bounds_m'][0] <= probe.x <= r['bounds_m'][2] and
                   r['bounds_m'][1] <= probe.y <= r['bounds_m'][3] for r in rooms):
            return 'exterior'
    return None


def _approach_conflicts(plan, door, geometry, moving_names):
    """Open fittings near another doorway's centered body approach.

    Rank collision-valid installations by clearance of a 0.175 m radius body
    traveling from the portal center to 0.45 m inside each connected room.
    This static bounding-box preference does not replace the mesh sweep or
    downstream whole-home passability/physics gates.
    """
    radius, depth = .175, .45
    rooms = {r['room_id']: r['bounds_m'] for r in plan.get('rooms', [])}
    bounds = []
    for name in moving_names:
        points = geometry[name]
        lo = [min(p[i] for p in points) for i in range(3)]
        hi = [max(p[i] for p in points) for i in range(3)]
        if hi[2] > .05 and lo[2] < 1.8:
            bounds.append((name, lo, hi))
    conflicts = []
    portals = []
    for other in plan.get('doors', []):
        if other['door_id'] == door['door_id']:
            continue
        portals.append((other['door_id'], other['wall_orientation'], other['door_interval_m'],
                        other['wall_line_m'], other.get('room_ids', [])))
    for adj in plan.get('topology_adjacencies', []):
        if not adj.get('open_connection'):
            continue
        interval = adj.get('open_interval_m') or adj.get('overlap_interval_m')
        if not interval or adj.get('wall_orientation') not in ('H', 'V') or adj.get('wall_line_m') is None:
            continue
        pid = adj.get('connection_id') or ('open__' + '__'.join(adj.get('room_ids', [])))
        portals.append((pid, adj['wall_orientation'], interval, adj['wall_line_m'], adj.get('room_ids', [])))
    for portal_id, orientation, interval, wall_line, room_ids in portals:
        axis = 0 if orientation == 'H' else 1
        center = [0., 0.]
        center[axis] = sum(interval)/2
        center[1-axis] = float(wall_line)
        for sign in (-1, 1):
            probe = center.copy(); probe[1-axis] += sign*depth
            connected = [rid for rid in room_ids if rid in rooms
                         and rooms[rid][0] <= probe[0] <= rooms[rid][2]
                         and rooms[rid][1] <= probe[1] <= rooms[rid][3]]
            if not connected:
                continue
            low = [min(a,b) for a,b in zip(center,probe)]
            high = [max(a,b) for a,b in zip(center,probe)]
            blockers = []
            for name, lo, hi in bounds:
                gap = math.hypot(*(max(lo[i]-high[i], low[i]-hi[i], 0.) for i in (0,1)))
                if gap < radius:
                    blockers.append(dict(object_name=name, centerline_clearance_m=gap))
            if blockers:
                conflicts.append(dict(door_id=portal_id, room_ids=connected,
                    centerline_xy_m=[center,probe], body_radius_m=radius, blockers=blockers))
    return conflicts


def _repair_orientation(bpy, plan, door, record):
    from mathutils import Matrix, Vector
    from verify_door_sweep import mesh_record, mesh_collision
    leaf = bpy.data.objects['door_leaf__'+record['door_id']]; rig = leaf.parent
    axis = 0 if door['wall_orientation'] == 'H' else 1
    old_pivot = Vector(record['hinge_xyz_m'])
    raw_pivot = Vector(record['original_hinge_xyz_m'])
    closed = Vector((0.,0.,0.)); closed[axis] = 1. if math.cos(math.radians(record['closed_yaw_deg'])) > .5 else -1.
    if axis == 1:
        closed[axis] = 1. if math.sin(math.radians(record['closed_yaw_deg'])) > .5 else -1.
    opened = Vector((0.,0.,0.))
    opened[1-axis] = 1. if rig.matrix_world.col[0][1-axis] > 0 else -1.
    owned = record['moving_objects']+record['fixed_objects']
    base = {}
    for name in owned:
        obj = bpy.data.objects[name]; obj.data.calc_loop_triangles()
        base[name] = dict(points=[obj.matrix_world@v.co for v in obj.data.vertices],
            triangles=[tuple(t.vertices) for t in obj.data.loop_triangles],
            faces=[tuple(p.vertices) for p in obj.data.polygons])
    # This bounded local choice uses permanent opening geometry. Furniture
    # placement reserves the resulting motion volume; the full source gate
    # subsequently checks every solid, including thresholds and furnishings.
    permanent = ('wall__', 'frame__', 'glass__', 'door_frame__', 'door_leaf__',
                 'door_leaf_detail__', 'door_handle__', 'door_hinge_pin__',
                 'door_hinge_plate__', 'door_hinge_continuous_bridge__', 'door_leaf_hinge_strap__')
    static = []
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH' or obj.name in owned or not obj.name.startswith(permanent) or obj.get('delivery_visual_only'):
            continue
        obj.data.calc_loop_triangles()
        static.append(mesh_record(obj.name, [obj.matrix_world@v.co for v in obj.data.vertices],
                                  [tuple(t.vertices) for t in obj.data.loop_triangles]))
    candidates = []; geometries = []
    for flip_hinge, flip_swing in ((False,False), (True,False), (False,True), (True,True)):
        if candidates and candidates[-1]['passed'] and not candidates[-1]['approach_conflicts']:
            break
        radial = -closed if flip_hinge else closed
        normal = -opened if flip_swing else opened
        low, high, face, _ = _opening(bpy, door, raw_pivot, normal, plan)
        pivot = raw_pivot.copy(); pivot[axis] = low+.006 if radial[axis] > 0 else high-.006
        pivot += normal*(face+.015)
        yaw = math.degrees(math.atan2(radial.y, radial.x))
        sign = 1 if radial.x*normal.y-radial.y*normal.x > 0 else -1
        room = _swing_room(plan, door, normal)
        geometry = {}
        for name, item in base.items():
            moving = name in record['moving_objects']
            before_x, before_y = (opened, -closed) if moving else (closed, opened)
            after_x, after_y = (normal, -radial) if moving else (radial, normal)
            geometry[name] = [pivot+after_x*(p-old_pivot).dot(before_x)+
                after_y*(p-old_pivot).dot(before_y)+Vector((0.,0.,p.z-old_pivot.z)) for p in item['points']]
        fixed = [mesh_record(name, geometry[name], base[name]['triangles']) for name in record['fixed_objects']]
        first = None; tested = 0
        if room is None:
            first = dict(status='unknown', reason='swing_side_not_a_declared_connected_room')
        for item in fixed:
            if first:
                break
            for obstacle in static:
                check = mesh_collision(item, obstacle)
                if check['status'] != 'clear':
                    first = dict(moving=item['name'], obstacle=obstacle['name'], angle_deg=None, **check); break
        for angle in range(91):
            if first:
                break
            tested += 1
            delta = math.radians(yaw+sign*angle)-math.atan2(normal.y, normal.x)
            rotation = Matrix.Rotation(delta,3,'Z')
            for name in record['moving_objects']:
                points = [pivot+rotation@(p-pivot) for p in geometry[name]]
                item = mesh_record(name, points, base[name]['triangles'])
                for obstacle in static+fixed:
                    check = mesh_collision(item, obstacle)
                    if check['status'] != 'clear':
                        first = dict(moving=name, obstacle=obstacle['name'], angle_deg=angle, **check); break
                if first:
                    break
        candidates.append(dict(hinge_side='low' if radial[axis] > 0 else 'high', swing_room=room,
            hinge_xyz_m=list(pivot), closed_yaw_deg=yaw, opening_sign=sign, opened_axis=list(normal),
            passed=first is None, tested_angles=tested, first_collision=first,
            approach_conflicts=_approach_conflicts(plan, door, geometry, record['moving_objects'])))
        geometries.append(geometry)
    evidence = dict(door_id=door['door_id'], candidates=candidates, selected_index=None,
        scope='permanent opening geometry and every fixed/moving hinge part; full scene sweep required separately',
        selection_preference='fewest neighboring doorway body-approach conflicts among mesh-sweep-valid orientations',
        angle_step_deg=1, opening_and_leaf_dimensions_unchanged=True,
        dimension_preservation_scope='between orientation candidates after procedural clearance fitting; not versus original authored leaf')
    feasible = [i for i,candidate in enumerate(candidates) if candidate['passed']]
    if not feasible:
        raise DoorInstallationFailure(evidence)
    selected = min(feasible, key=lambda i:len(candidates[i]['approach_conflicts']))
    evidence['selected_index'] = selected
    record['orientation_repair'] = evidence
    if selected == 0:
        return
    choice = candidates[selected]; geometry = geometries[selected]
    for name in owned:
        obj = bpy.data.objects[name]; matrix = obj.matrix_world.copy()
        obj.parent = None; obj.matrix_world = matrix
        _geometry(bpy, obj, (geometry[name], base[name]['faces']))
    pivot = Vector(choice['hinge_xyz_m']); normal = Vector(choice['opened_axis'])
    rig.location = pivot; rig.rotation_euler.z = math.atan2(normal.y, normal.x)
    bpy.context.view_layer.update()
    frame_names = record['frame_objects']
    if choice['hinge_side'] != candidates[0]['hinge_side']:
        frame_names = [frame_names[1], frame_names[0], frame_names[2]]
    mount = bpy.data.objects[frame_names[0]]
    for name, role in zip(frame_names, ('hinge_jamb', 'strike_jamb', 'head')):
        bpy.data.objects[name]['frame_role'] = role
    mount['mount_kind'] = 'solid_frame_hinge_jamb'
    bpy.data.objects[frame_names[1]]['mount_kind'] = 'solid_frame_strike_jamb'
    for parent, names in ((mount, record['fixed_objects']), (rig, record['moving_objects'])):
        for name in names:
            obj = bpy.data.objects[name]; matrix = obj.matrix_world.copy()
            obj.parent = parent; obj.matrix_world = matrix; obj['hinge_xyz_m'] = list(pivot)
    rig['closed_yaw_deg'] = choice['closed_yaw_deg']; rig['opening_sign'] = choice['opening_sign']
    leaf['hinge_xy_m'] = list(pivot[:2]); leaf['hinge_closed_yaw_deg'] = choice['closed_yaw_deg']
    leaf['hinge_opening_sign'] = choice['opening_sign']
    record.update(hinge_xyz_m=list(pivot), closed_yaw_deg=choice['closed_yaw_deg'],
                  opening_sign=choice['opening_sign'], fixed_parent=mount.name, frame_objects=frame_names)
    bpy.context.view_layer.update()


def apply(bpy, plan):
    from mathutils import Vector
    bpy.context.view_layer.update()
    records = []
    for door in plan.get('doors', []):
        did = door['door_id']; leaf = bpy.data.objects.get('door_leaf__'+did)
        if leaf is None:
            raise ValueError('Missing authored door leaf '+did)
        if leaf.get('hinge_contract_version'):
            raise ValueError('Door rig already authored')
        old_pivot = Vector((*leaf['hinge_xy_m'], 0.))
        original = [leaf.matrix_world@v.co for v in leaf.data.vertices]
        axis = 0 if door['wall_orientation'] == 'H' else 1
        closed = Vector((0., 0., 0.))
        closed[axis] = 1. if sum(door['door_interval_m'])/2 > old_pivot[axis] else -1.
        center = sum(original, Vector())/len(original)
        opened = Vector((0., 0., 0.))
        opened[1-axis] = 1. if center[1-axis] > old_pivot[1-axis] else -1.
        low, high, face, jamb_names = _opening(bpy, door, old_pivot, opened, plan)
        gap = .006; width = high-low-2*gap
        if width <= .14:
            raise ValueError('Opening too narrow for generated door '+did)
        pivot = old_pivot.copy()
        pivot[axis] = low+gap if closed[axis] > 0 else high-gap
        pivot += opened*(face+.015)
        soffit = bpy.data.objects.get('wall__door_lintel__'+did+'__structural_soffit_shadow')
        ceiling = float(door['door_height_m'])
        if soffit:
            ceiling = min(ceiling, min((soffit.matrix_world@v.co).z for v in soffit.data.vertices))
        bottom = gap; top = ceiling-gap
        thickness = max(p.dot(closed) for p in original)-min(p.dot(closed) for p in original)
        original_dimensions = dict(radial_width=max(p.dot(opened) for p in original)-min(p.dot(opened) for p in original),
                                   thickness=thickness, height=max(p.z for p in original)-min(p.z for p in original))
        installed_dimensions = dict(radial_width=width, thickness=thickness, height=top-bottom)
        if top-bottom <= .1 or thickness <= 0:
            raise ValueError('Invalid generated leaf dimensions '+did)
        # In the authored open pose radial X points along opened; normal Y
        # points opposite closed. The same rigid basis rotates about the pin.
        def world(r, n, z):
            return pivot+opened*r-closed*n+Vector((0., 0., z))
        def fixed_world(r, n, z):
            return pivot+closed*r+opened*n+Vector((0., 0., z))
        _geometry(bpy, leaf, _box(world, (0., width), (-.010-thickness, -.010), (bottom, top)))
        objects = [o for o in bpy.context.scene.objects if o.type == 'MESH' and o.get('portal_id') == did and o != leaf]
        heights = [bottom+(top-bottom)*fraction for fraction in (.18, .5, .82)]
        pins = [o for o in objects if o.name.startswith('door_hinge_pin__')]
        plates = sorted((o for o in objects if o.name.startswith('door_hinge_plate__')), key=lambda o:o.name)
        straps = sorted((o for o in objects if o.name.startswith('door_leaf_hinge_strap__')), key=lambda o:o.name)
        bridges = sorted((o for o in objects if o.name.startswith('door_hinge_continuous_bridge__')), key=lambda o:o.name)
        if len(pins) != 1 or len(plates) != 3 or len(straps) != 3 or len(bridges) != 3:
            raise ValueError('Incomplete generated hinge hardware '+did)
        frame_origin = old_pivot.copy(); frame_origin[axis] = low if closed[axis] > 0 else high
        back = _opening(bpy, door, old_pivot, -opened, plan)[2]
        frames = _frame(bpy, did, frame_origin, closed, opened, high-low, face, back, ceiling,
                        list(plates[0].data.materials),
                        head_top=float(door['door_height_m']) if plan.get('rooms') and door.get('room_ids') else None)
        fixed = [*pins, *plates, *bridges]; moving = []
        _geometry(bpy, pins[0], _joined(*[_barrel(fixed_world, 0., .004, z-.030, z+.030) for z in heights]))
        pins[0]['hinge_pin_count'] = 3
        for plate, strap, bridge, z in zip(plates, straps, bridges, heights):
            _geometry(bpy, plate, _box(fixed_world, (-.060, -.010), (-.009, -.006), (z-.0275, z+.0275)))
            _geometry(bpy, strap, _joined(
                _box(world, (.008, .070), (-.009, -.006), (z-.012, z+.012)),
                _barrel(world, .005, .009, z-.012, z+.012)))
            # The two fixed knuckles are separated from the moving knuckle
            # by 2mm axially. Their mounting tabs never cross its Z interval.
            parts = []
            for lo, hi in ((z-.026, z-.014), (z+.014, z+.026)):
                parts.extend([_barrel(fixed_world, .005, .009, lo, hi),
                              _box(fixed_world, (-.012, -.004), (-.008, -.006), (lo, hi))])
            _geometry(bpy, bridge, _joined(*parts))
            bridge['hinge_connected_to_wall'] = True
            bridge['hinge_connected_to_leaf'] = False
            moving.append(strap)
        for obj in objects:
            if not obj.name.startswith('door_handle__'):
                continue
            points = [obj.matrix_world@v.co for v in obj.data.vertices]
            old_center = sum(points, Vector())/len(points)
            radial_fraction = (old_center-old_pivot).dot(opened)/float(door['door_width_m'])
            half_normal = (max(p.dot(closed) for p in points)-min(p.dot(closed) for p in points))/2
            new_center = world(radial_fraction*width, -.010+half_normal+.001, old_center.z)
            _geometry(bpy, obj, ([p+new_center-old_center for p in points], [tuple(p.vertices) for p in obj.data.polygons]))
            moving.append(obj)
        mount = frames[0]
        mount['mount_kind'] = 'solid_frame_hinge_jamb'
        mount['measured_jamb_objects'] = jamb_names
        rig = bpy.data.objects.new('door_hinge_joint__'+did, None)
        bpy.context.scene.collection.objects.link(rig); rig.location = pivot
        rig.empty_display_type = 'ARROWS'; rig.empty_display_size = .12
        closed_yaw = math.degrees(math.atan2(closed.y, closed.x))
        sign = 1 if closed.x*opened.y-closed.y*opened.x > 0 else -1
        rig.rotation_euler.z = math.atan2(opened.y, opened.x)
        bpy.context.view_layer.update()
        for parent, children in ((mount, fixed), (rig, [leaf, *moving])):
            for obj in children:
                matrix = obj.matrix_world.copy(); obj.parent = parent; obj.matrix_world = matrix
                obj['hinge_xyz_m'] = list(pivot)
                obj['installation_geometry_version'] = 'rhg.discrete_split_hinge.v1'
        leaf['hinge_xy_m'] = list(pivot[:2]); leaf['hinge_contract_version'] = 'rhg.house_door_hinge.v1'
        leaf['door_leaf_height_m'] = top-bottom
        leaf['hinge_closed_yaw_deg'] = closed_yaw; leaf['hinge_opening_sign'] = sign
        rig['joint_type'] = 'revolute'; rig['joint_axis'] = 'Z'; rig['closed_yaw_deg'] = closed_yaw
        rig['opening_sign'] = sign; rig['lower_limit_deg'] = 0.; rig['upper_limit_deg'] = 90.
        records.append(dict(door_id=did, hinge_object=rig.name, moving_parent=rig.name, fixed_parent=mount.name,
            hinge_xyz_m=list(pivot), original_hinge_xyz_m=list(old_pivot), closed_yaw_deg=closed_yaw,
            opening_sign=sign, limits_deg=[0., 90.], floor_gap_m=bottom, top_z_m=top,
            leaf_radial_span_m=[0., width], jamb_gaps_m=[gap, gap], top_gap_m=gap,
            original_authored_leaf_dimensions_m=original_dimensions,
            installed_leaf_dimensions_m=installed_dimensions,
            leaf_dimensions_changed_for_procedural_clearance_fitting=any(abs(original_dimensions[k]-installed_dimensions[k]) > 1e-6 for k in original_dimensions),
            leaf_fitting_scope='generated procedural door only; fixed planned portal interval, imported asset dimensions untouched',
            measured_jamb_objects=jamb_names, separate_frame_present=True,
            frame_objects=[obj.name for obj in frames], frame_wall_gap_m=.001,
            frame_leaf_jamb_gap_m=.003, frame_leaf_top_gap_m=.001,
            pin_count=3, pin_radius_m=.004, pin_length_m=.060, knuckle_inner_radius_m=.005,
            knuckle_outer_radius_m=.009, knuckle_axial_gap_m=.002, hinge_heights_m=heights,
            moving_objects=[o.name for o in [leaf, *moving]], fixed_objects=[o.name for o in fixed],
            door_opening_unchanged=True, clearance_reason='measured jambs and soffit; face-mounted split hinges',
            qualification='requires_actual_PhysX_open_close_and_mesh_sweep'))
    bpy.context.view_layer.update()
    doors = {door['door_id']:door for door in plan.get('doors', [])}
    from door_leaf_fallback import policy,omit_failed_leaf,make_receipt,SCENE_KEY
    selected_policy=policy();retained=[];omitted=[]
    for record in records:
        try:
            _repair_orientation(bpy, plan, doors[record['door_id']], record)
        except DoorInstallationFailure as error:
            if selected_policy=='strict':raise
            omitted.append(omit_failed_leaf(bpy,plan,doors[record['door_id']],error.evidence))
        else:retained.append(record)
    result=dict(schema='rhg.house_door_hinge.v1',door_denominator=len(retained),doors=retained)
    if selected_policy!='strict':
        receipt=make_receipt(plan,omitted,selected_policy)
        bpy.context.scene[SCENE_KEY]=json.dumps(receipt,sort_keys=True)
        result['door_leaf_fallback']=receipt
    return result
