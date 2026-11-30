"""Restore missing USD MDL graphs using the official NVIDIA compiler and baker.

Correctly imported native graphs are preserved. The old translator is retained
only behind an explicit legacy control for frozen compatibility comparisons.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# Source-inspected generated shader variants and their channel-operation helpers.
APPROVED_BODY_SHA256 = {
    'ue4_texture_lerp': {'4fdae7a92187fa8fbddac663665aad83fa7f27858f2456d415550cbecc97d1cb',
                         '0e38aa5fff7a4a1824fcef05555c9e96fa9f70dd253755d1fb9d108fcc998cbe',
                         'dbddc852471161174772e858f725dd115ab094b18a3e3ace188c4d5e2ec65ffa'},
    'ue4_texture_lerp_invert_roughness': {'84c47345b4a6711e71f53a8e21b59095f7807e6948f4f2c9b206d1a387550f5e'},
    'ue4_mbase_gloss': {'b4e303bdfeb3ba5fb108fc664a7058047bb80830e44808b860ffafed0a2b491e',
                      'a0f2211aab69b7a7a1ee3c1024922b7a863125dac621abaf7396d39093f422b2'},
    'ue4_fresnel_channels': {'d93cb1419313559bcf49cc73a0733dece05d0ac0512eaa24d6458925cbeaf305'},
}
APPROVED_HELPER_SHA256 = {
    'OmniUe4Base.mdl': '120c77592587dddc2e5b532875efb214d405abc20909893469905fbd191f143c',
    'OmniUe4Function.mdl': 'e7582c730d040ea63973e4d1119a9e2acfef3b9d673035eb225d6df66e7e8a04',
}


def normalized_text_sha256(text):
    return hashlib.sha256(re.sub(r'\s+', '', text).encode()).hexdigest()


def validate_shader_operations(family, text, dependencies):
    if 'let {' not in text:
        raise ValueError('Unsupported source shader body')
    body_hash = normalized_text_sha256(text.split('let {', 1)[1])
    if body_hash not in APPROVED_BODY_SHA256[family]:
        raise ValueError(f'Unreviewed source shader operations: {body_hash}')
    helpers = {}
    for dependency in dependencies:
        name = Path(dependency).name
        if name in APPROVED_HELPER_SHA256:
            actual = normalized_text_sha256(Path(dependency).read_text())
            if actual != APPROVED_HELPER_SHA256[name]:
                raise ValueError(f'Unreviewed source shader helper: {dependency}')
            helpers[name] = actual
    if set(helpers) != set(APPROVED_HELPER_SHA256):
        raise ValueError('Required source shader channel-operation helpers missing')
    return {'normalized_body_sha256': body_hash, 'normalized_helper_sha256': helpers}


def parse_defaults(text):
    result = {}
    pattern = r'^\s*(?:uniform\s+)?(float[234]?|int|bool|texture_2d)\s+(\w+)\s*=\s*([^\r\n]+)'
    for kind, name, literal in re.findall(pattern, text, re.MULTILINE):
        literal = literal.strip().rstrip(',')
        if kind == 'texture_2d':
            match = re.fullmatch(r'texture_2d\("([^"\n]+)"\s*,\s*::tex::gamma_(linear|srgb)\)', literal)
            if match:
                result[name] = {'path': match[1], 'color_space': 'Non-Color' if match[2] == 'linear' else 'sRGB'}
        elif kind == 'bool' and literal in ('true', 'false'):
            result[name] = literal == 'true'
        elif kind in ('int', 'float'):
            try:
                result[name] = float(literal) if kind == 'float' else int(literal)
            except ValueError:
                pass
        else:
            match = re.fullmatch(r'float[234]\(([^()]+)\)', literal)
            if match:
                try:
                    result[name] = [float(x) for x in match[1].split(',')]
                except ValueError:
                    pass
    return result


def template_family(text):
    if '::OmniUe4Base(' not in text:
        raise ValueError('Unsupported MDL surface template: not generated OmniUe4Base')
    if all(token in text for token in ('ColorIsTexType', 'ColorFalloffFreshnelIor', 'RoughnessIsTexType')):
        return 'ue4_fresnel_channels'
    if all(token in text for token in ('IsBaseColorTex','BaseColor_UVA','IsGlossTex','Gloss_UVA','EmissiveIntensity')):
        return 'ue4_mbase_gloss'
    if all(token in text for token in ('Diffuse_Color', 'dTex_Amount', 'dTexture_Contrast', 'Roughness_Color', 'Normal_Amount')):
        if 'let {' in text and normalized_text_sha256(text.split('let {',1)[1]) in APPROVED_BODY_SHA256['ue4_texture_lerp_invert_roughness']:
            return 'ue4_texture_lerp_invert_roughness'
        return 'ue4_texture_lerp'
    raise ValueError('Unsupported generated MDL parameter schema')


def validate_parameters(family, authored, text):
    if not re.search(r'float\s+OpacityMask_mdl\s*=\s*1\.0\s*;', text):
        raise ValueError('Unsupported nonconstant source opacity operation')
    if family.startswith('ue4_texture_lerp'):
        allowed = {'offset_U', 'offset_V', 'Size_U', 'Size_V', 'Tile_U', 'Tile_V', 'UV_Rotate', 'MaxTexCoordIndex', 'Normal_Amount', 'Bump_Amount'}
        for channel in ('Diffuse', 'Metallic', 'Roughness', 'Specular', 'Normal', 'Bump'):
            allowed.update({channel + '_Texture', channel + 'UV_scale'})
        for channel, prefix in (('Diffuse','d'), ('Metallic','m'), ('Roughness','r'), ('Specular','s')):
            allowed.update({channel + '_Color', prefix + 'Tex_Amount', prefix + 'Texture_Contrast'})
    elif family == 'ue4_mbase_gloss':
        allowed = {'PolygonOffset','MaxTexCoordIndex','EmissiveIntensity','IsNormalTex','Normal_Tex','Normal_UVA'}
        for channel in ('BaseColor','Metallic','Specular','Gloss','Emissive'):
            allowed.update({'Is'+channel+'Tex',channel+'_Color',channel+'_Tex',channel+'_UVA'})
        for name,value in authored.items():
            if name.endswith(('_UVA','_Color')):
                valid = isinstance(value,(list,tuple)) and len(value)==4 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in value)
            elif name.endswith('_Tex'):
                valid = isinstance(value,dict) and isinstance(value.get('path'),str)
            else:
                valid = isinstance(value,(int,float)) and math.isfinite(value)
            if not valid:
                raise ValueError('Unsupported typed M_BaseMaterial parameter: '+name)
    else:
        allowed = {'MaxTexCoordIndex', 'IsFlip', 'IsNormal', 'NormalIntensity', 'NormalTex', 'NormalUVW', 'NormalOffset', 'PolygonOffset'}
        for channel in ('Color', 'Metallic', 'Roughness', 'Specular', 'Emission'):
            for suffix in ('', '_2'):
                allowed.update({channel + name + suffix for name in ('Color', 'Tex', 'UVW', 'Offset', 'FalloffFloat')})
            allowed.update({channel + name for name in ('Float', 'IsTexType', 'FalloffFreshnelIor', 'FalloffValue1Type', 'FalloffValue2Type')})
    unknown = set(authored) - allowed
    if unknown:
        raise ValueError(f'Unsupported authored MDL parameters: {sorted(unknown)}')


def require_value(name, authored, defaults):
    if name in authored:
        return authored[name]
    if name in defaults:
        return defaults[name]
    raise ValueError(f'Authored MDL input and template default both missing: {name}')


def resolve_texture(value, mdl_path):
    if not isinstance(value, dict) or not value.get('path'):
        raise ValueError(f'Invalid authored texture locator: {value}')
    candidates = []
    if value.get('resolved_path'):
        candidates.append(Path(value['resolved_path']))
    if value.get('authored_layer'):
        candidates.append(Path(value['authored_layer']).parent / value['path'])
    candidates.append(Path(mdl_path).parent / value['path'])
    for path in candidates:
        if path.is_file():
            return path.resolve()
    raise FileNotFoundError(f'Active source texture missing: {value["path"]}; template={mdl_path}')


def mdl_search_roots():
    return [Path(value).resolve() for value in os.environ.get('RHG_MDL_SEARCH_PATH','').split(os.pathsep) if value]


def resolve_mdl_program(value,source):
    try:
        return resolve_texture(value,source)
    except FileNotFoundError:
        for root in mdl_search_roots():
            program=root/value['path']
            if program.is_file():
                return program.resolve()
    raise FileNotFoundError('MDL program dependency missing: '+str(value.get('path'))+'; source='+str(source))


def mdl_dependencies(path):
    dependencies, pending = {}, [Path(path)]
    while pending:
        current = pending.pop().resolve()
        if str(current) in dependencies:
            continue
        dependencies[str(current)] = sha256(current)
        text=re.sub(r'"(?:\\.|[^"\\])*"|//[^\r\n]*|/\*[\s\S]*?\*/',
                    lambda match:match[0] if match[0].startswith('"') else '',current.read_text())
        imports=re.findall(r'\busing\s+([.\w:]+)\s+import\s+[\w*]+|\bimport\s+([.\w:]+)(?:::)?\*?\s*;',text)
        for using_module,import_module in imports:
            module=using_module or import_module
            relative=module.startswith('.')
            level=len(module)-len(module.lstrip('.'))
            parts=[part for part in module.lstrip('.:').split('::') if part]
            if not relative and parts[0] in {'anno','base','df','debug','limits','math','scene','state','tex'}:
                continue
            roots=[current.parent]+mdl_search_roots()
            if relative and level>1:
                roots=[current.parents[level-1]]
            helper=None
            for count in range(len(parts),0,-1):
                for root in roots:
                    candidate=root.joinpath(*parts[:count]).with_suffix('.mdl')
                    if candidate.is_file():
                        helper=candidate
                        break
                if helper:break
            if helper is None:
                raise FileNotFoundError(f'Authored MDL helper missing: {module}; parent={current}')
            pending.append(helper)
    return dependencies


def source_dependencies(item, meshes=None, compatibility=None, bpy=None):
    paths = {Path(item['canonical_path']), Path(item.get('runtime_path') or item['canonical_path'])}
    source = Path(item.get('runtime_path') or item['canonical_path'])
    if source.suffix.lower() in ('.usd', '.usda', '.usdc', '.usdz'):
        from pxr import Usd, UsdShade
        stage = Usd.Stage.Open(str(source))
        if stage:
            paths.update(Path(layer.realPath) for layer in stage.GetUsedLayers() if not layer.anonymous and layer.realPath)
            # Capture authored dependencies before conversion, including failed conversions.
            for prim in stage.Traverse():
                if not prim.IsA(UsdShade.Shader):
                    continue
                asset_attribute = prim.GetAttribute('info:mdl:sourceAsset')
                if not asset_attribute or not asset_attribute.Get():
                    continue
                try:
                    template = resolve_mdl_program(plain(asset_attribute.Get(), asset_attribute), source)
                except FileNotFoundError:
                    continue
                if os.environ.get('RHG_MDL_BACKEND','official_sdk')=='legacy':
                    paths.update(Path(path) for path in mdl_dependencies(template))
                for socket in UsdShade.Shader(prim).GetInputs():
                    value = socket.Get()
                    if hasattr(value, 'path') and value.path:
                        try:
                            paths.add(resolve_texture(plain(value, socket.GetAttr()), template))
                        except FileNotFoundError:
                            pass
    if source.suffix.lower() == '.gltf':
        document = json.loads(source.read_text())
        for section in ('buffers', 'images'):
            paths.update(source.parent / record['uri'] for record in document.get(section, []) if record.get('uri') and not record['uri'].startswith('data:'))
    for mesh in meshes or []:
        for slot in mesh.material_slots:
            if slot.material and slot.material.node_tree:
                pending, seen = [slot.material.node_tree], set()
                while pending:
                    tree = pending.pop()
                    if tree.as_pointer() in seen:
                        continue
                    seen.add(tree.as_pointer())
                    for node in tree.nodes:
                        nested = getattr(node, 'node_tree', None)
                        if nested:
                            pending.append(nested)
                        image = getattr(node, 'image', None)
                        if image and image.filepath:
                            path = Path(bpy.path.abspath(image.filepath) if bpy else image.filepath)
                            if path.is_file():
                                paths.add(path)
    result = {str(path.resolve()): sha256(path) for path in paths if path.is_file()}
    for material in (compatibility or {}).get('translated_materials', []):
        result.update(material['mdl_dependency_sha256'])
        result.update({record['path']: record['sha256'] for record in material['active_texture_resources']})
    return result


def plain(value, attribute=None):
    if hasattr(value, 'path'):
        layer = attribute.GetPropertyStack()[0].layer.realPath if attribute is not None and attribute.GetPropertyStack() else ''
        return {'path': value.path, 'resolved_path': value.resolvedPath, 'authored_layer': layer}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return [plain(v) for v in value]


def surface_connected(material):
    tree = material.node_tree
    return bool(tree and any(n.bl_idname == 'ShaderNodeOutputMaterial' and n.inputs['Surface'].is_linked for n in tree.nodes))


class Builder:
    def __init__(self, bpy, material, authored, defaults, mdl_path):
        self.bpy, self.material, self.authored, self.defaults, self.mdl_path = bpy, material, authored, defaults, mdl_path
        self.template_text = Path(mdl_path).read_text()
        material.use_nodes = True
        material.node_tree.nodes.clear()
        self.nodes, self.links = material.node_tree.nodes, material.node_tree.links
        self.resources = {}
        self.bsdf = self.node('ShaderNodeBsdfPrincipled')
        output = self.node('ShaderNodeOutputMaterial')
        self.links.new(self.bsdf.outputs['BSDF'], output.inputs['Surface'])
        self.uv = self.node('ShaderNodeTexCoord').outputs['UV']

    def value(self, name):
        return require_value(name, self.authored, self.defaults)

    def node(self, kind):
        return self.nodes.new(kind)

    def connect(self, value, socket):
        if hasattr(value, 'is_output'):
            self.links.new(value, socket)
        else:
            socket.default_value = value

    def math(self, operation, a, b=0):
        node = self.node('ShaderNodeMath')
        node.operation = operation
        self.connect(a, node.inputs[0])
        self.connect(b, node.inputs[1])
        return node.outputs[0]

    def vector(self, operation, a, b):
        node = self.node('ShaderNodeVectorMath')
        node.operation = operation
        self.connect(a, node.inputs[0])
        if operation == 'SCALE':
            self.connect(b, node.inputs['Scale'])
        else:
            self.connect(b, node.inputs[1])
        return node.outputs['Vector'] if operation != 'DOT_PRODUCT' else node.outputs['Value']

    def combine(self, x, y, z=0):
        node = self.node('ShaderNodeCombineXYZ')
        for value, socket in zip((x,y,z), node.inputs):
            self.connect(value, socket)
        return node.outputs[0]

    def separate(self, vector):
        node = self.node('ShaderNodeSeparateXYZ')
        self.connect(vector, node.inputs[0])
        return list(node.outputs)

    def flip_v(self, uv):
        x, y, _ = self.separate(uv)
        return self.combine(x, self.math('SUBTRACT', 1, y))

    def rotate(self, uv, angle):
        node = self.node('ShaderNodeVectorRotate')
        node.rotation_type = 'Z_AXIS'
        self.connect(uv, node.inputs['Vector'])
        node.inputs['Angle'].default_value = angle
        return node.outputs[0]

    def lerp(self, a, b, factor):
        node = self.node('ShaderNodeMixRGB')
        node.blend_type = 'MIX'
        self.connect(factor, node.inputs[0])
        self.connect(a, node.inputs[1])
        self.connect(b, node.inputs[2])
        return node.outputs[0]

    def power_color(self, color, contrast):
        channels = self.separate(color)
        return self.combine(*(self.math('POWER', self.math('MAXIMUM', c, .000001), contrast) for c in channels))

    def texture(self, name, uv):
        authored = self.value(name)
        locator = dict(authored)
        default = self.defaults.get(name, {})
        locator['color_space'] = default.get('color_space', 'Non-Color' if 'Normal' in name else 'sRGB')
        path = resolve_texture(locator, self.mdl_path)
        image = self.bpy.data.images.load(str(path), check_existing=False)
        image.colorspace_settings.name = locator['color_space']
        if not image.has_data:
            image.pixels[0]
        if min(image.size) <= 0 or not image.has_data:
            raise ValueError(f'Authored source image did not load: {path}')
        node = self.node('ShaderNodeTexImage')
        node.image = image
        node.extension = 'REPEAT'
        self.connect(uv, node.inputs['Vector'])
        self.resources[str(path)] = {'path': str(path), 'sha256': sha256(path), 'color_space': locator['color_space']}
        return node.outputs['Color']

    def rgb(self, value):
        return tuple(value[:3]) + (1.,)

    def red(self, value):
        return self.separate(value)[0] if hasattr(value, 'is_output') else float(value[0])

    def apply(self, channel, value):
        mapping = {'Color': 'Base Color', 'Metallic': 'Metallic', 'Roughness': 'Roughness', 'Specular': 'Specular IOR Level', 'Emission': 'Emission Color'}
        self.connect(value if channel in ('Color', 'Emission') else self.red(value), self.bsdf.inputs[mapping[channel]])
        if channel == 'Emission':
            self.bsdf.inputs['Emission Strength'].default_value = 1

    def unpack_rg_normal(self, texture):
        r, g, _ = self.separate(texture)
        x = self.math('SUBTRACT', self.math('MULTIPLY', r, 2), 1)
        y = self.math('SUBTRACT', self.math('MULTIPLY', g, 2), 1)
        squares = self.math('ADD', self.math('MULTIPLY', x, x), self.math('MULTIPLY', y, y))
        z = self.math('SQRT', self.math('MAXIMUM', self.math('SUBTRACT', 1, squares), 0))
        return self.combine(x, y, z)

    def tangent_normal(self, vector):
        x, y, z = self.separate(vector)
        vector = self.combine(x, self.math('MULTIPLY', y, -1), z)
        normalized = self.vector('NORMALIZE', vector, (0,0,0))
        encoded = self.vector('ADD', self.vector('SCALE', normalized, .5), (.5,.5,.5))
        node = self.node('ShaderNodeNormalMap')
        node.inputs['Strength'].default_value = 1
        self.connect(encoded, node.inputs['Color'])
        return node.outputs['Normal']

    def ue4_uv(self, channel):
        u, v, _ = self.separate(self.flip_v(self.uv))
        size_u = float(self.value('Size_U')) if 'Size_U' in self.template_text else 1
        size_v = float(self.value('Size_V')) if 'Size_V' in self.template_text else 1
        u = self.math('MULTIPLY', u, float(self.value('Tile_U')) / size_u)
        v = self.math('MULTIPLY', v, float(self.value('Tile_V')) / size_v)
        centered = self.vector('SUBTRACT', self.combine(u, v), (.5,.5,0))
        rotated = self.rotate(centered, math.radians(float(self.value('UV_Rotate'))))
        offset = (.5 + float(self.value('offset_U')), .5 + float(self.value('offset_V')), 0)
        mapped = self.vector('ADD', rotated, offset)
        return self.flip_v(self.vector('SCALE', mapped, float(self.value(channel + 'UV_scale'))))

    def base_uv(self, channel, suffix=''):
        scale = self.value(channel + 'UVW' + suffix)
        offset = self.value(channel + 'Offset' + suffix)
        uv = self.flip_v(self.uv)
        uv = self.vector('MULTIPLY', uv, (float(scale[0]), float(scale[1]), 1))
        uv = self.vector('ADD', uv, (float(offset[0]), 1 - float(scale[1]) - float(offset[1]), 0))
        uv = self.vector('SUBTRACT', uv, (.5,.5,0))
        uv = self.rotate(uv, float(scale[2]) * math.tau)
        return self.flip_v(self.vector('ADD', uv, (.5,.5,0)))

    def ue4_channels(self, invert_roughness=False):
        for source, target, prefix in [('Diffuse', 'Color', 'd'), ('Metallic', 'Metallic', 'm'), ('Roughness', 'Roughness', 'r'), ('Specular', 'Specular', 's')]:
            constant = self.rgb(self.value(source + '_Color'))
            amount = float(self.value(prefix + 'Tex_Amount'))
            if amount:
                texture = self.texture(source + '_Texture', self.ue4_uv(source))
                if source == 'Roughness' and invert_roughness:
                    channels = self.separate(texture)
                    texture = self.combine(*(self.math('SUBTRACT',1,value) for value in channels))
                texture = self.power_color(texture, float(self.value(prefix + 'Texture_Contrast')))
                value = self.lerp(constant, texture, amount)
            else:
                value = constant
            self.apply(target, value)
        amount = float(self.value('Normal_Amount'))
        bump = float(self.value('Bump_Amount'))
        tangent = (0,0,1)
        if amount:
            texture = self.texture('Normal_Texture', self.ue4_uv('Normal'))
            unpacked = self.unpack_rg_normal(texture)
            tangent = self.vector('ADD', self.vector('SCALE', self.vector('SUBTRACT', unpacked, (0,0,1)), amount), (0,0,1))
        if bump:
            uv = self.ue4_uv('Bump')
            height = self.red(self.texture('Bump_Texture', uv))
            du = self.math('MULTIPLY', self.math('SUBTRACT', self.red(self.texture('Bump_Texture', self.vector('ADD', uv, (.005,0,0)))), height), bump)
            dv = self.math('MULTIPLY', self.math('SUBTRACT', self.red(self.texture('Bump_Texture', self.vector('ADD', uv, (0,-.005,0)))), height), bump)
            source_bump = self.combine(du, dv, 1)
            if hasattr(tangent, 'is_output'):
                x, y, z = self.separate(tangent)
            else:
                x, y, z = tangent
            t = self.combine(x, y, self.math('ADD', z, 1))
            dot = self.vector('DOT_PRODUCT', t, source_bump)
            tangent = self.vector('SUBTRACT', self.vector('SCALE', t, dot), self.vector('SCALE', source_bump, self.math('ADD', z, 1)))
        if amount or bump:
            self.connect(self.tangent_normal(tangent), self.bsdf.inputs['Normal'])

    def base_channel_value(self, channel, suffix='', selector=None):
        mode = float(self.value(channel + 'IsTexType')) if selector is None else float(selector)
        if mode < 1:
            if channel in ('Color', 'Emission'):
                return self.rgb(self.value(channel + 'Color' + suffix))
            if suffix:
                return self.rgb(self.value(channel + 'Color' + suffix))
            scalar = float(self.value(channel + 'Float'))
            return (scalar,scalar,scalar,1)
        if abs(mode - 1) <= .00001:
            return self.texture(channel + 'Tex' + suffix, self.base_uv(channel, suffix))
        scalar = float(self.value(channel + 'FalloffFloat' + suffix))
        return (scalar,scalar,scalar,1)

    def mbase_uv(self,channel):
        scale = self.value(channel+'_UVA')
        uv = self.vector('MULTIPLY',self.flip_v(self.uv),(float(scale[0]),float(scale[1]),1))
        uv = self.vector('SUBTRACT',uv,(.5,.5,0))
        # The generated body divides radians by -2pi, then multiplies by 2pi.
        uv = self.rotate(uv,-float(scale[2])*6.283185/(2*3.141592))
        return self.flip_v(self.vector('ADD',uv,(.5,.5,0)))

    def mbase_channel_value(self,channel):
        if abs(float(self.value('Is'+channel+'Tex'))-1) <= .00001:
            return self.texture(channel+'_Tex',self.mbase_uv(channel))
        return self.rgb(self.value(channel+'_Color'))

    def mbase_channels(self):
        if float(self.value('PolygonOffset')) != 0:
            raise ValueError('Unsupported nonzero source PolygonOffset displacement')
        if abs(float(self.value('IsNormalTex'))-1) <= .00001:
            normal = self.unpack_rg_normal(self.texture('Normal_Tex',self.mbase_uv('Normal')))
            self.connect(self.tangent_normal(normal),self.bsdf.inputs['Normal'])
        for source,target in (('BaseColor','Color'),('Metallic','Metallic'),('Specular','Specular')):
            self.apply(target,self.mbase_channel_value(source))
        gloss = self.red(self.mbase_channel_value('Gloss'))
        roughness = self.math('SUBTRACT',1,gloss)
        self.apply('Roughness',self.combine(roughness,roughness,roughness))
        intensity = float(self.value('EmissiveIntensity'))
        if intensity:
            emission = self.mbase_channel_value('Emissive')
            emission = self.vector('SCALE',emission,intensity) if hasattr(emission,'is_output') else tuple(value*intensity for value in emission[:3])+(1.,)
            self.apply('Emission',emission)

    def base_channels(self):
        normal = None
        if float(self.value('IsNormal')) == 1 and float(self.value('NormalIntensity')):
            x, y, z = self.separate(self.unpack_rg_normal(self.texture('NormalTex', self.base_uv('Normal'))))
            intensity = float(self.value('NormalIntensity'))
            normal = self.tangent_normal(self.combine(self.math('MULTIPLY', x, intensity), self.math('MULTIPLY', y, intensity), z))
            self.connect(normal, self.bsdf.inputs['Normal'])
        for channel in ('Color', 'Metallic', 'Roughness', 'Specular', 'Emission'):
            mode = float(self.value(channel + 'IsTexType'))
            if mode <= 1:
                value = self.base_channel_value(channel)
            else:
                first = self.base_channel_value(channel, selector=self.value(channel + 'FalloffValue1Type'))
                second = self.base_channel_value(channel, suffix='_2', selector=self.value(channel + 'FalloffValue2Type'))
                ior = min(100, max(0, float(self.value(channel + 'FalloffFreshnelIor'))))
                if ior <= 0:
                    raise ValueError(f'Invalid source Fresnel IOR: {ior}')
                node = self.node('ShaderNodeFresnel')
                node.inputs['IOR'].default_value = max(ior, 1 / ior)
                if normal is not None:
                    self.connect(normal, node.inputs['Normal'])
                value = self.lerp(first, second, node.outputs['Fac'])
            self.apply(channel, value)
        if float(self.value('PolygonOffset')) != 0:
            raise ValueError('Unsupported nonzero source PolygonOffset displacement')


def _apply_legacy_source_material_compatibility(item, meshes, bpy):
    source = Path(item.get('runtime_path') or item['canonical_path'])
    report = {'compatibility_script_sha256': sha256(__file__), 'translated_materials': [], 'mesh_slot_bindings': [],
              'source_material_mode':'native_importer_graph'}
    if source.suffix.lower() not in ('.usd', '.usda', '.usdc', '.usdz'):
        return report
    from pxr import Usd, UsdGeom, UsdShade
    stage = Usd.Stage.Open(str(source))
    if not stage:
        raise ValueError(f'USD source stage unavailable: {source}')
    mesh_prims = {}
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Mesh):
            mesh_prims.setdefault(prim.GetName(), []).append(prim)
    translated = {}
    for mesh in meshes:
        name = mesh.name.split(f'entity__{item["entity_id"]}__', 1)[-1]
        names = [name, re.sub(r'\.\d{3}$', '', name)]
        matches = [prim for candidate in names for prim in mesh_prims.get(candidate, [])]
        matches = {str(p.GetPath()): p for p in matches}
        for slot_index, slot in enumerate(mesh.material_slots):
            material = slot.material
            if material is None or surface_connected(material) and material.name not in translated:
                continue
            if len(matches) != 1:
                raise ValueError(f'Cannot verify exact USD mesh binding: {name}: {list(matches)}')
            prim = next(iter(matches.values()))
            bound = []
            for binding_prim in [prim] + [subset.GetPrim() for subset in UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Imageable(prim))]:
                source_material, relationship = UsdShade.MaterialBindingAPI(binding_prim).ComputeBoundMaterial()
                if source_material:
                    bound.append((source_material, relationship))
            possible_names = {material.name, re.sub(r'\.\d{3}$', '', material.name)}
            candidates = {str(mat.GetPath()): (mat, rel) for mat, rel in bound if mat.GetPrim().GetName() in possible_names}
            if len(candidates) != 1:
                raise ValueError(f'USD material binding ambiguous: {name}/{material.name}: {list(candidates)}')
            source_material, relationship = next(iter(candidates.values()))
            material_path = str(source_material.GetPath())
            report['mesh_slot_bindings'].append({'mesh_object_name': mesh.name, 'source_mesh_prim_path': str(prim.GetPath()),
                                                'slot_index': slot_index, 'source_material_prim_path': material_path,
                                                'binding_relationship': str(relationship.GetPath())})
            if material.name in translated:
                continue
            connection = None
            for render_context in ('mdl', ''):
                output = source_material.GetSurfaceOutput(render_context)
                candidate = output.GetConnectedSource() if output else None
                if candidate and candidate[0].GetPrim().GetAttribute('info:mdl:sourceAsset'):
                    connection = candidate
                    break
            if not connection:
                raise ValueError(f'No authored MDL surface connection: {material_path}')
            shader = UsdShade.Shader(connection[0].GetPrim())
            asset_attribute = shader.GetPrim().GetAttribute('info:mdl:sourceAsset')
            asset = plain(asset_attribute.Get(), asset_attribute)
            mdl_path = resolve_mdl_program(asset, source)
            text = mdl_path.read_text()
            family = template_family(text)
            defaults = parse_defaults(text)
            mdl_dependency_sha256 = mdl_dependencies(mdl_path)
            operation_identity = validate_shader_operations(family, text, mdl_dependency_sha256)
            authored = {}
            for input_socket in shader.GetInputs():
                attribute = input_socket.GetAttr()
                if attribute.GetConnections():
                    raise ValueError(f'Unsupported connected MDL parameter: {attribute.GetPath()}')
                authored[input_socket.GetBaseName()] = plain(input_socket.Get(), attribute)
            validate_parameters(family, authored, text)
            builder = Builder(bpy, material, authored, defaults, mdl_path)
            if family.startswith('ue4_texture_lerp'):
                builder.ue4_channels(invert_roughness=family=='ue4_texture_lerp_invert_roughness')
            elif family == 'ue4_mbase_gloss':
                builder.mbase_channels()
            else:
                builder.base_channels()
            record = {'blender_material_name': material.name, 'source_material_prim_path': material_path,
                      'source_shader_prim_path': str(shader.GetPath()), 'mdl_template_path': str(mdl_path),
                      'mdl_template_sha256': sha256(mdl_path), 'family': family, 'authored_inputs': authored,
                      'mdl_dependency_sha256': mdl_dependency_sha256,
                      'reviewed_operation_identity': operation_identity,
                      'template_defaults': defaults, 'active_texture_resources': list(builder.resources.values()),
                      'translation': 'authored PBR constants, texture selectors, Fresnel, UV transforms and source normal strength',
                      'normal_bump_translation': 'source RG normal Z reconstruction; source UV-space red finite differences 0.005; source RNM blend',
                      'renderer_equivalence_limits': 'Principled GGX evaluates the authored PBR channels in Cycles; no bitwise MDL shader-engine equivalence is asserted'}
            translated[material.name] = record
            report['translated_materials'].append(record)
            report['source_material_mode'] = 'translated_mdl'
            report['converter_version'] = sha256(__file__)
    return report


def apply_source_material_compatibility(item,meshes,bpy):
    from prepared_materials import resolve_reference, load_library, export_library
    offline=os.environ.get('RHG_MATERIAL_PHASE')=='offline_prepare'
    reference=resolve_reference(item)
    if reference:
        return load_library(item,meshes,bpy,reference,require_acceptance=not offline)
    if not offline:
        for mesh in meshes:
            if not mesh.material_slots or any(not slot.material or not surface_connected(slot.material) for slot in mesh.material_slots):
                raise ValueError('Missing offline prepared material: '+item['entity_id'])
        return {'compatibility_script_sha256':sha256(__file__),'translated_materials':[],
                'source_material_mode':'native_importer_graph','material_execution':'preserve_native_graph',
                'mdl_compile_requests':0}
    backend=os.environ.get('RHG_MDL_BACKEND','official_sdk')
    if backend=='legacy':report=_apply_legacy_source_material_compatibility(item,meshes,bpy)
    elif backend=='official_sdk':
        from official_mdl_adapter import apply_source_material_compatibility as apply_official
        report=apply_official(item,meshes,bpy,sys.modules[__name__])
    else:raise ValueError('Unknown MDL backend: '+backend)
    if report.get('translated_materials'):
        reference=export_library(item,meshes,bpy,report)
        report['prepared_material_artifact']=reference
        item['prepared_material_artifact']=reference
    return report
