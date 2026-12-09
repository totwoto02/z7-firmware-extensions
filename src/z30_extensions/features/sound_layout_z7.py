# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
"""Private Z7 sound page and state contracts."""
from ..platform.z7_380 import BASE

STATE_ANCHOR = 0xA1833548
SETUP_OBJECT = 0xA1837BEC  # Page 411 (0x19B), owns SETUP_META_SOURCE (0xA1874640).
SETUP_META_SOURCE = 0x11F10854
AUDIO_BUSY_FLAG = 0xA188D190  # Native audio state byte (0=idle, 1=playing, 2=stopping).
CUSTOM_SOUND_ID = 17  # Highest valid Z7 sound slot (native range check rejects >= 18).

# Dynamic string slots 120..145 sit inside the verified unused Z7 range 115..176,
# avoiding stock slot 40 (0x28) used by native UI code at 0x10391D7E.
LABEL_BASE = 120
LABEL_ENTRY = LABEL_BASE
LABEL_TITLE = LABEL_BASE + 1
LABEL_ROOT_START = LABEL_BASE + 2
LABEL_SWITCH_START = LABEL_BASE + 6
LABEL_FILES_START = LABEL_BASE + 8
LABEL_SWITCH_TITLE = LABEL_BASE + 13
LABEL_FILES_TITLE = LABEL_BASE + 14
LABEL_ENABLED_VAL = LABEL_BASE + 15
LABEL_SELECTED_VAL = LABEL_BASE + 16
LABEL_EMPTY = LABEL_BASE + 17
LABEL_CURRENT = LABEL_BASE + 18
LABEL_SWITCH_VAL_START = LABEL_BASE + 19
LABEL_FILES_VAL_START = LABEL_BASE + 21

PAGE_INDEX = 0x1C5A
FILES_INDEX = PAGE_INDEX + 1
SWITCH_INDEX = PAGE_INDEX + 2
PAGE_OFFSET = 64
WAV_OFFSET = 128
PCM_OFFSET = 17472
MAX_DATA = 17280
STATE_SIZE = PCM_OFFSET + MAX_DATA * 12
FILES_OFFSET = STATE_SIZE
SWITCH_OFFSET = STATE_SIZE + 44
NEW_SIZE = STATE_SIZE + 88
MAGIC = 0x5A33534E
BUSY, ENABLED, LENGTH, SELECTED, PENDING, RESULT = 32, 36, 40, 44, 48, 52
SUCCESS = 0x04390080

# Control IDs initially use the same values as Z30.  The Z7 builder scans the
# stock page table and rejects collisions before writing an image.
ROOT_IDS = (0x2222, 0x2224, 0x2226, 0x224E)
FILE_IDS = (0x2250, 0x2265, 0x22B1, 0x2280, 0x2290)
SWITCH_IDS = (0x23F6, 0x23F8)
ENTRY_ID = 0x2333

# Z7 native event map roles.
SOURCE_EVENTS_LENGTH = 55
ACTIVATION_EVENTS = (0x239, 0x23E, 0x252, 0x25F)
ACTIVATION_DESTINATION = 0x3A0
NEUTRAL_DESTINATION_A = 0x3A0
NEUTRAL_DESTINATION_B = 0x3A1
NAVIGATION = frozenset({
    0x10404F8B, 0x10404F8D, 0x10404FB3, 0x10404F6F,
    0x10404F7B, 0x10404F87, 0x10404FEF,
})

# Z7 config is inlined into a larger native function; patch the call site
# 0x1006BD54 with a short BL to a cave trampoline that calls our tail config.
CONFIG_CALL_SITE = 0x1006BD54
CONFIG_CALL_SITE_EXPECTED = bytes.fromhex('fff71efd')
CONFIG_CAVE = 0x1002D804
DATA_ENTRY = 0x1006BFE6
DATA_CONTINUATION = 0x1006BFF1
LEAF_TEMPLATE_PAGE = 0x2A
HEADER_OBJECT_ID = 0x203

# Verified stock instruction windows for Z7 C 3.80 sound hooks.
HOOK_EXPECTED = {
    'row': bytes.fromhex('2de9ff4f8046806a83b0'),
    'getter': bytes.fromhex('072802464ff0000008d24e48'),
    'shot': bytes.fromhex('25486946801e9047'),
    'data': bytes.fromhex('70b5134c0646144d86b0'),
    'route': bytes.fromhex('2de9f04705000e4640f2a039'),
}
