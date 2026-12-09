"""Compose stock-relative Nikon Z7 C 3.80 firmware features."""
from .plan import Plan
from .patch import Edit
from .features.liveview_dual import build as build_dual, VIDEO_STOCK_WINDOWS
from .platform import z7_380 as z7_platform

PRESETS = ('full', 'liveview-dual', 'shutter-sound', 'film-sim')


def build(source, preset='full'):
    if preset not in PRESETS:
        raise ValueError(f'Unknown feature preset: {preset!r}; expected one of {PRESETS}')
    if preset == 'liveview-dual':
        return build_dual(source)
    plan = Plan(source, z7_platform)
    if preset == 'full':
        dual, report = build_dual(source)
        plan.tail.extend(dual[len(source) - 2:-2])
        plan.edits.extend(Edit(int(e['offset'], 16), bytes.fromhex(e['expected_hex']),
                              bytes.fromhex(e['replacement_hex']), e['name']) for e in report['edits'])
        plan.features['liveview_dual'] = {'hooks': report['hooks'], 'mask_rom_address': report['mask_rom_address']}
    if preset in ('full', 'shutter-sound'):
        from .features.shutter_sound import add as add_sound
        add_sound(plan)
    if preset == 'film-sim':
        from .features.film_sim import add as add_film_sim
        add_film_sim(plan)
    output, report = plan.finish()
    for address, expected in VIDEO_STOCK_WINDOWS:
        if output[address - z7_platform.BASE:address - z7_platform.BASE + len(expected)] != expected:
            raise ValueError('Video shutter differs from stock')
    report['preset'] = preset
    report['video_shutter_stock'] = True
    return output, report
