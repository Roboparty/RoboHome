"""Room-relative soft light and bounded per-view exposure from actual pixels.

Adapted design from the 2026-08 asset-first studio. No material replacement,
texture repair, fixed room coordinates or claims of semantic visual acceptance.
"""
import math


def configure(bpy,rooms,height,plan=None):
    from mathutils import Vector
    scene=bpy.context.scene
    # Dynamic render engines can be absent from RNA enum_items in background
    # Blender even when Cycles is installed. Assignment must succeed explicitly.
    scene.render.engine='CYCLES'
    if scene.render.engine!='CYCLES':raise RuntimeError('PMP20 publication rendering requires actual Cycles')
    scene.cycles.use_denoising=True
    scene.cycles.seed=0
    scene.cycles.use_animated_seed=False
    scene.cycles.use_adaptive_sampling=True
    scene.cycles.adaptive_threshold=.008
    scene.cycles.max_bounces=10
    scene.cycles.diffuse_bounces=4
    scene.cycles.glossy_bounces=4
    scene.cycles.transmission_bounces=6
    scene.cycles.sample_clamp_indirect=8
    scene.view_settings.view_transform='AgX'
    scene.view_settings.look='AgX - Medium High Contrast'
    scene.render.image_settings.color_depth='16'
    removed=[]
    for obj in list(scene.objects):
        if obj.type=='LIGHT':
            removed.append(obj.name);bpy.data.objects.remove(obj,do_unlink=True)
    world=bpy.data.worlds.new('pmp20_daylight_world');world.use_nodes=True;scene.world=world
    background=world.node_tree.nodes.get('Background')
    background.inputs['Color'].default_value=(.72,.82,.90,1.)
    background.inputs['Strength'].default_value=.34
    data=bpy.data.lights.new('pmp20_daylight_sun','SUN');sun=bpy.data.objects.new(data.name,data);scene.collection.objects.link(sun)
    sun.rotation_euler=tuple(math.radians(v) for v in (28.,-22.,28.))
    data.energy=2.;data.color=(1.,.95,.88);data.angle=math.radians(10.)
    records=[]
    for room in rooms.values():
        x0,y0,x1,y1=room['bounds_m'];width=x1-x0;depth=y1-y0
        center=((x0+x1)/2,(y0+y1)/2)
        power_scale=max(.35,min(1.35,width*depth/(5.8*4.8)))
        for index,(xr,yr,power,color) in enumerate(((-.28,.18,430.,(1.,.96,.90)),(.28,-.08,360.,(.78,.88,1.)))):
            data=bpy.data.lights.new(f'pmp20_softbox_{room["room_id"]}_{index}','AREA')
            obj=bpy.data.objects.new(data.name,data);scene.collection.objects.link(obj)
            obj.location=(center[0]+xr*width,center[1]+yr*depth,height-.22)
            obj.rotation_euler=(Vector((*center,.9))-obj.location).to_track_quat('-Z','Y').to_euler()
            data.energy=power*power_scale;data.shape='DISK';data.size=min(width,depth)*.42;data.color=color
            records.append({'room_id':room['room_id'],'location':list(obj.location),'energy_w':data.energy,'size_m':data.size,'color':list(data.color),'reference_power_w':power,'room_area_power_scale':power_scale})
    window_lights=[]
    for window in (plan or {}).get('windows',[]):
        room=rooms[window['room_id']];a,b=window['window_interval_m'];line=window['wall_line_m']
        z0,z1=window.get('sill_height_m',.9),window.get('head_height_m',2.4)
        x0,y0,x1,y1=room['bounds_m'];target=((x0+x1)/2,(y0+y1)/2,1.)
        inward={'W':(1,0),'E':(-1,0),'S':(0,1),'N':(0,-1)}[window['side']]
        xy=[(a+b)/2,line] if window['wall_orientation']=='H' else [line,(a+b)/2]
        data=bpy.data.lights.new('pmp20_window_'+window['window_id'],'AREA');obj=bpy.data.objects.new(data.name,data);scene.collection.objects.link(obj)
        obj.location=(xy[0]+.12*inward[0],xy[1]+.12*inward[1],(z0+z1)/2)
        obj.rotation_euler=(Vector(target)-obj.location).to_track_quat('-Z','Y').to_euler()
        data.shape='RECTANGLE';data.size=b-a;data.size_y=z1-z0;data.energy=420.*max(.35,min(1.4,(b-a)*(z1-z0)/2.5));data.color=(.82,.90,1.)
        window_lights.append({'window_id':window['window_id'],'location':list(obj.location),'energy_w':data.energy,'size_m':[data.size,data.size_y]})
    return {'reference':'high-quality-pmp20-20260828-r2 / asset_first_diverse_hq10 daylight',
            'render_engine':scene.render.engine,'sampling_seed':0,'animated_seed':False,
            'color_management':'AgX - Medium High Contrast','world_strength':.34,
            'sun':{'energy':2.,'angle_deg':10.,'rotation_deg':[28.,-22.,28.]},
            'placement':'room_relative','fill_lights':records,'window_lights':window_lights,
            'replaced_runtime_light_names':removed,'source_materials_modified':False,
            'adaptation':'original warm/cool ratios; powers scaled by room/window area; no photographic window backdrops added'}


def exposure_scout(bpy,path,*,timing=None,exposure_values=None):
    from pathlib import Path
    import hashlib
    scene=bpy.context.scene
    saved=(scene.render.resolution_x,scene.render.resolution_y,scene.cycles.samples,scene.view_settings.exposure)
    image_settings=scene.render.image_settings
    output_settings=(scene.render.filepath,scene.render.film_transparent,image_settings.file_format,image_settings.color_mode,image_settings.color_depth)
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);image=None
    try:
        scene.render.resolution_x=320
        scene.render.resolution_y=max(160,round(320*saved[1]/saved[0]))
        scene.cycles.samples=16;scene.view_settings.exposure=0
        scene.render.film_transparent=True
        image_settings.file_format='OPEN_EXR';image_settings.color_mode='RGBA';image_settings.color_depth='32'
        scene.render.filepath=str(path)
        if timing is None:
            bpy.ops.render.render(write_still=True)
        else:
            timing.call(path.stem+'.scout_render',bpy.ops.render.render,write_still=True)
        # Background Blender can expose an empty Render Result pixel buffer.
        # Decode the durable linear EXR independently and retain it as evidence.
        image=bpy.data.images.load(str(path),check_existing=False)
        pixels=list(image.pixels)
        luminances=sorted(.2126*pixels[i]+.7152*pixels[i+1]+.0722*pixels[i+2] for i in range(0,len(pixels),4) if pixels[i+3]>.5)
        if not luminances:raise ValueError('Exposure scout has no visible pixels')
        median=luminances[len(luminances)//2];p99=luminances[min(len(luminances)-1,int(.99*len(luminances)))]
        # Match the PMP20 display-referred exposure target, rather than forcing
        # every material palette to a fixed linear middle gray.
        image_settings.file_format='PNG';image_settings.color_depth='8'
        candidates=[]
        values_to_try=exposure_values or (-1.5,-1.25,-1.,-.75,-.5,-.25,0.,.25,.5)
        for exposure in values_to_try:
            scene.view_settings.exposure=exposure
            preview=path.with_name(path.stem+f'_EV{exposure:+.2f}.png')
            image.save_render(filepath=str(preview),scene=scene)
            decoded=bpy.data.images.load(str(preview),check_existing=False)
            try:
                decoded.colorspace_settings.name='Non-Color';values=list(decoded.pixels)
                rgb=[values[i:i+3] for i in range(0,len(values),4) if values[i+3]>.5]
                mean=sum(sum(v)/3 for v in rgb)/len(rgb)*255
                flat=[v*255 for row in rgb for v in row];std=math.sqrt(sum((v-mean)**2 for v in flat)/len(flat))
                highlight=sum(max(row)>=250/255 for row in rgb)/len(rgb)
                score=((mean-145)/45)**2+(max(0,58-mean)/8)**2*12+(max(0,mean-215)/8)**2*20+(max(0,12-std)/2)**2*20+(max(0,highlight-.18)/.05)**2*16
                candidates.append({'exposure_ev':exposure,'mean_luma':mean,'channel_stddev':std,'highlight_fraction':highlight,'score':score,'path':str(preview)})
            finally:bpy.data.images.remove(decoded)
        if max(c['mean_luma'] for c in candidates)-min(c['mean_luma'] for c in candidates)<1.:
            raise ValueError('PMP20 tone-map exposure candidates did not change actual pixels')
        selected=min(candidates,key=lambda c:(c['score'],abs(c['exposure_ev'])))
        exposure=selected['exposure_ev']
        return {'exposure_ev':exposure,'linear_luminance_median':median,'linear_luminance_p99':p99,
                'allowed_range_ev':[min(values_to_try),max(values_to_try)],'scout_samples':16,'target_display_mean_luma':145.,
                'candidate_metrics':candidates,'selected_metrics':selected,
                'scout_path':str(path),'scout_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                'semantic_quality':'not_assessed','method':'PMP20_display_luminance_and_highlight_score_on_actual_foreground'}
    finally:
        if image is not None:bpy.data.images.remove(image)
        scene.render.resolution_x,scene.render.resolution_y,scene.cycles.samples,scene.view_settings.exposure=saved
        scene.render.filepath,scene.render.film_transparent=output_settings[:2]
        image_settings.file_format=output_settings[2];image_settings.color_mode=output_settings[3];image_settings.color_depth=output_settings[4]
