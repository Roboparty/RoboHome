"""Rule table of the envelope layout (layout_rules.yaml next to this file), resolved for one profile.

`load('current')` gives exactly the numbers envelope_layout used before the table existed; `load('proposed')` gives the first
batch of v1 changes. Profiles and value forms are described at the top of layout_rules.yaml.
"""
import functools
from pathlib import Path

import yaml

PATH = Path(__file__).with_name('layout_rules.yaml')
DOC_KEYS = {'rule', 'note', 'source'}
TUPLE_KEYS = ('gap', 'face_range', 'around')


class RulesError(ValueError):
    pass


def _chain(profile, bases):
    """The profile and the profiles it derives from, nearest first (profiles: {name: {base: other}})."""
    out = [profile]
    while bases.get(out[-1]):
        out.append(bases[out[-1]])
        if len(out) > 8:
            raise RulesError('profile base chain too long or circular: %s' % out)
    return out


def _pick(value, profile, profiles, bases=None):
    """Resolve {profile: value} forms anywhere inside `value`. A derived profile without its own entry takes its base's."""
    if isinstance(value, dict):
        if value and set(value) <= set(profiles):
            for name in _chain(profile, bases or {}):
                if name in value:
                    return _pick(value[name], profile, profiles, bases)
            raise RulesError('value %r has no entry for profile %r' % (value, profile))
        return {k: _pick(v, profile, profiles, bases) for k, v in value.items()}
    if isinstance(value, list):
        return [_pick(v, profile, profiles, bases) for v in value]
    return value


def profile_names(data):
    profiles = data['profiles']
    return list(profiles) if isinstance(profiles, (list, dict)) else []


def _spec(raw, name):
    spec = {k: v for k, v in raw.items() if k not in DOC_KEYS and k != 'feature' and v is not None}   # null = not set in this profile
    if 'sizes' not in spec or 'mount' not in spec or 'priority' not in spec:
        raise RulesError('spec %s needs mount, sizes and priority' % name)
    spec['sizes'] = [tuple(float(x) for x in s) for s in spec['sizes']]
    if any(len(s) != 3 or min(s) <= 0 for s in spec['sizes']):
        raise RulesError('spec %s: every size is (w, d, h) > 0' % name)
    for key in TUPLE_KEYS:
        if isinstance(spec.get(key), list):
            spec[key] = tuple(spec[key])
    return spec


class Rules:
    """Numbers of one profile. specs: semantic -> spec (same layout as the former envelope_layout.SPECS)."""

    def __init__(self, data, profile, path):
        profiles = profile_names(data)
        bases = {k: (v or {}).get('base') for k, v in data['profiles'].items()} if isinstance(data['profiles'], dict) else {}
        if profile not in profiles:
            raise RulesError('unknown layout rules profile %r (known: %s)' % (profile, ', '.join(profiles)))
        self.profile, self.path, self.version = profile, str(path), str(data.get('version'))
        resolved = _pick({k: v for k, v in data.items() if k != 'profiles'}, profile, profiles, bases)
        self.constants = dict(resolved['constants'])
        self.features = {k: bool(v) for k, v in resolved['features'].items()}
        self.access = dict(resolved['access'])
        self.inset = dict(resolved.get('inset') or {})
        self.specs = {}
        for name, raw in resolved['specs'].items():
            feature = raw.get('feature')
            if feature is not None and feature not in self.features:
                raise RulesError('spec %s names unknown feature %s' % (name, feature))
            if feature is None or self.features[feature]:
                self.specs[name] = _spec(raw, name)
        self.variants = {}
        for name, raw in (resolved.get('variants') or {}).items():
            feature = raw.get('feature')
            if feature not in self.features:
                raise RulesError('variant %s names unknown feature %s' % (name, feature))
            if raw['semantic'] not in self.specs:
                raise RulesError('variant %s of unknown semantic %s' % (name, raw['semantic']))
            if self.features[feature]:
                self.variants.setdefault(raw['semantic'], []).append(dict(name=name, when=raw['when'], spec=_spec(raw['spec'], name)))
        for name, spec in self.specs.items():
            for key in ('beside', 'in_front_of', 'parent', 'above', 'faces', 'under'):
                target = spec.get(key)
                if target is not None and target not in self.specs:
                    raise RulesError('spec %s: %s=%s is not a spec' % (name, key, target))

    def feature(self, name):
        return self.features[name]

    def c(self, name):
        return self.constants[name]

    def summary(self):
        return dict(profile=self.profile, version=self.version, path=self.path,
                    features=sorted(k for k, v in self.features.items() if v))


@functools.lru_cache(maxsize=8)
def _load(profile, path):
    data = yaml.safe_load(Path(path).read_text())
    if data.get('schema') != 'rhg.layout_rules.v1':
        raise RulesError('%s is not a rhg.layout_rules.v1 table' % path)
    return Rules(data, profile, path)


def load(profile=None, path=None):
    """Rules of `profile` (default: the table's default_profile, i.e. current)."""
    path = str(path or PATH)
    if profile is None:
        profile = yaml.safe_load(Path(path).read_text()).get('default_profile', 'current')
    return _load(profile, path)
