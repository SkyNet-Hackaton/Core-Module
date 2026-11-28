"""Core-owned allowlist for spoken diagnostic guides.

The AI module may return synthetic guides from its knowledge base, but Core
speaks only the IDs listed here and only the bounded step shape below. Unknown
guides, approved FAQ documents and arbitrary text fall back to the normal
dialog instead of being read aloud.
"""

GUIDE_IDS = frozenset({
    'guide_internet_one_device',
    'guide_internet_all_devices',
    'guide_slow_wifi',
})
MAX_STEPS = 3
MAX_STEP_LENGTH = 300


def allowed_guide(guide):
    if not isinstance(guide, dict) or guide.get('synthetic') is not True:
        return None
    guide_id = guide.get('guide_id')
    if guide_id not in GUIDE_IDS:
        return None
    steps = guide.get('steps')
    if not isinstance(steps, list) or not steps:
        return None
    clean = [step.strip() for step in steps if isinstance(step, str) and step.strip()]
    if not clean or len(clean) > MAX_STEPS or any(len(step) > MAX_STEP_LENGTH for step in clean):
        return None
    title = guide.get('title') if isinstance(guide.get('title'), str) else ''
    intro = guide.get('intro') if isinstance(guide.get('intro'), str) else ''
    return {
        'guide_id': guide_id,
        'title': title[:200],
        'intro': intro[:500],
        'steps': clean,
        'synthetic': True,
    }
