"""Purpose-specific shallow door panels sharing the dwelling's selected finish."""


def design_for(door):
    types=set(door.get('room_types',[]))
    if door.get('exterior') or 'exterior' in types:
        return 'entry',.030,[(.12,.88,.10,.90)]
    if 'bathroom' in types:
        return 'bathroom',.020,[(.27,.73,.12,.88)]
    if 'balcony' in types:
        return 'balcony',.018,[(.12,.46,.10,.90),(.54,.88,.10,.90)]
    if 'kitchen' in types:
        return 'kitchen',.018,[(.15,.85,.12,.34),(.15,.85,.41,.63),(.15,.85,.70,.92)]
    return 'bedroom',.020,[(.16,.84,.10,.43),(.16,.84,.54,.90)]


def apply(bpy,plan,policy,geometry_signature):
    if policy=='none':return {'policy':policy,'changed':False,'doors':[]}
    if policy!='follow_home_v1':raise ValueError('Unknown door design policy')
    doors={d['door_id']:d for d in plan.get('doors',[])}
    leaves=[o for o in bpy.context.scene.objects if o.type=='MESH' and o.name.startswith('door_leaf__')]
    records=[]
    for leaf in leaves:
        door_id=str(leaf.get('portal_id') or leaf.name[len('door_leaf__'):])
        if door_id not in doors:raise ValueError('Door leaf has no authored portal')
        before=geometry_signature(leaf)
        points=[leaf.matrix_world@v.co for v in leaf.data.vertices]
        lo=[min(v[i] for v in points) for i in range(3)]
        hi=[max(v[i] for v in points) for i in range(3)]
        wide=max((0,1),key=lambda i:hi[i]-lo[i]);thin=1-wide
        if hi[thin]-lo[thin]>.12:raise ValueError('Door detail requires an axis-aligned thin authored leaf')
        purpose,strip,panels=design_for(doors[door_id]);made=[]
        width,height=hi[wide]-lo[wide],hi[2]-lo[2]
        for face,normal in enumerate((lo[thin]-.0015,hi[thin]+.0015)):
            for number,(a,b,c,d) in enumerate(panels):
                left,right=lo[wide]+a*width,lo[wide]+b*width
                bottom,top=lo[2]+c*height,lo[2]+d*height
                rectangles=[(left,right,bottom,bottom+strip),(left,right,top-strip,top),
                            (left,left+strip,bottom+strip,top-strip),(right-strip,right,bottom+strip,top-strip)]
                for edge,(x0,x1,z0,z1) in enumerate(rectangles):
                    location=[0.,0.,(z0+z1)/2];location[wide]=(x0+x1)/2;location[thin]=normal
                    dimensions=[0.,0.,z1-z0];dimensions[wide]=x1-x0;dimensions[thin]=.004
                    bpy.ops.mesh.primitive_cube_add(size=1,location=location)
                    obj=bpy.context.object;obj.name=f'door_leaf_detail__{door_id}_{face}_{number}_{edge}'
                    obj.dimensions=dimensions;bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
                    bevel=obj.modifiers.new('soft_panel_edge','BEVEL');bevel.width=.0012;bevel.segments=2
                    bpy.ops.object.modifier_apply(modifier=bevel.name)
                    for material in leaf.data.materials:obj.data.materials.append(material)
                    world=obj.matrix_world.copy();obj.parent=leaf;obj.matrix_world=world
                    obj['derived_from_door_leaf']=leaf.name;obj['door_purpose']=purpose
                    obj['portal_id']=door_id;obj['structural_object_id']=obj.name
                    made.append(obj.name)
        if geometry_signature(leaf)!=before:raise ValueError('Door panel detail modified the authored leaf')
        leaf['door_purpose']=purpose
        records.append({'door_id':door_id,'leaf':leaf.name,'purpose':purpose,'panel_rectangles_normalized':panels,
                        'detail_objects':made,'original_leaf_geometry_sha256':before,'original_leaf_unchanged':True,
                        'maximum_relief_outside_leaf_m':.0035,'finish':'same_selected_dwelling_door_family',
                        'solid_leaf_and_opening_dimensions_retained':True})
    return {'policy':policy,'changed':bool(records),'doors':records,'furniture_changed':False,
            'purpose_variation':'panel_proportions','mechanical_performance':'not_certified'}
