"""Place the reviewed table end against the west wall, with two chairs per long side."""

def point_after(point,pose):
    x,y=point[:2];ox,oy=pose['old_bbox_center_xy_m'];nx,ny=pose['center_xy_m']
    return [nx-(y-oy),ny+(x-ox)]


def plan_group(entities,*,west_wall_x,table_center_y,wall_gap=.02,chair_gap=.08):
    tables=[e for e in entities if e['category']=='dining_table']
    chairs=[e for e in entities if e['category']=='dining_chair']
    if len(tables)!=1 or len(chairs)!=4 or len(entities)!=5:raise ValueError('Expected one table and four existing chairs')
    if min(wall_gap,chair_gap)<0:raise ValueError('Negative installation gaps')
    table=tables[0];lo,hi=table['world_bbox_m'];width=hi[1]-lo[1];depth=hi[0]-lo[0]
    if width<=depth:raise ValueError('Expected the source table long edge to run north/south')
    cx=west_wall_x+wall_gap+width/2;cy=table_center_y
    poses={}
    def place(e,x,y):
        low,high=e['world_bbox_m'];w=high[1]-low[1];h=high[0]-low[0];front=e['world_front_vector_xy']
        poses[e['entity_id']]=dict(old_bbox_center_xy_m=[(low[0]+high[0])/2,(low[1]+high[1])/2],
            center_xy_m=[x,y],bounds_xy_m=[x-w/2,y-h/2,x+w/2,y+h/2],yaw_deg=(e['yaw_deg']+90.)%360.,
            rotation_deg=90.,front=[-front[1],front[0]])
    place(table,cx,cy)
    old_cx=(lo[0]+hi[0])/2
    for side in (-1,1):
        group=[e for e in chairs if (sum(q[0] for q in e['world_bbox_m'])/2-old_cx)*side>0]
        if len(group)!=2:raise ValueError('Expected two chairs on each original long side')
        for slot,e in zip((-.25,.25),sorted(group,key=lambda e:-sum(q[1] for q in e['world_bbox_m']))):
            low,high=e['world_bbox_m'];chair_depth=high[0]-low[0]
            place(e,cx+slot*width,cy+side*(depth/2+chair_gap+chair_depth/2))
    return dict(table_id=table['entity_id'],poses=poses,west_wall_x=west_wall_x,wall_gap_m=wall_gap,chair_front_gap_m=chair_gap,
                placement_space_room_ids=['dining','living'],table_center_y_m=table_center_y)
