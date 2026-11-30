"""Use the standard launcher required by native SDF collision cooking."""
import os


def make_app(config, output):
    if os.environ.get('RHG_PHYSICS_ONLY') == '1':
        raise RuntimeError('The rendering-free experimental launcher is not qualified for cold native SDF cooking')
    from isaacsim import SimulationApp
    return SimulationApp(config)


def simulation_options():
    return {}


def runtime_mode():
    return 'standard_simulation_app'
