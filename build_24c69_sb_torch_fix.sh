#!/bin/bash
set -euo pipefail

export XNUDEPS=/opt/work/ios27_mi17/pudding-build-1o1c7ljh/trial-rgkpz37n/deps
export THEOS=/opt/work/ios27_mi17/pudding-build-1o1c7ljh/inputs/theos
export DARWIN_SDK=/opt/work/xcode/sdk16/iPhoneOS16.5.sdk
export DARWIN_LD="$THEOS/toolchain/linux/iphone/bin/ld"
export LDID="$THEOS/toolchain/linux/iphone/bin/ldid"
export IOS=/opt/work/ios27_mi17/ios27
export OBJ="$IOS/obj"
export BOARD=none
export HAKIOS=/opt/work/ios27_mi17/hyper-90a5447
export PACSTRIP="$HAKIOS/arch/arm64/tools/pacstrip"
export PATH="$XNUDEPS/host/bin:$THEOS/toolchain/linux/iphone/bin:$PATH"

RN="$HAKIOS/darwin" source "$HAKIOS/darwin/userland/env.sh"

python3 - << 'PYEOF'
import os
from pathlib import Path

hakios = Path(os.environ['HAKIOS'])
obj = Path(os.environ['OBJ'])
src = (hakios / 'components/flashlight/sb_flashlight.c').read_text()

old_fn = '''/* the light on (power + level 1) or off (level 0 + power off) through an AVFlashlight */
static void
av_power(id av, bool on)
{
\tid error = nil;

\tif (av == nil) {
\t\treturn;
\t}
\tif (on) {
\t\tBOOL p = MSG(BOOL, id, SEL, id *)(av, sel_registerName("turnPowerOnWithError:"), &error);
\t\tBOOL l = MSG(BOOL, id, SEL, float, id *)(av, sel_registerName("setFlashlightLevel:withError:"), 1.0f, &error);
\t\tfl_say("on (power %d, level %d)", p, l);
\t} else {
\t\tMSG(BOOL, id, SEL, float, id *)(av, sel_registerName("setFlashlightLevel:withError:"), 0.0f, &error);
\t\tMSG(void, id, SEL)(av, sel_registerName("turnPowerOff"));
\t\tfl_say("off");
\t}
}'''

assert old_fn in src, 'av_power anchor not found in sb_flashlight.c'

new_fn = '''/*
 * v3 non-blocking flashlight control:
 * Hook AVFlashlight methods directly so SBUIFlashlightController (Lock Screen + Control Center +
 * Dynamic Island) NEVER blocks SpringBoard's main thread on synchronous cameracaptured XPC!
 */
static unsigned long long lit_level = 4;
static float av_cur_level = 0.0f;
static uint32_t last_sent_permille = 0xffffffffu;
static bool av_hooked = false;
static IMP orig_av_turn_on, orig_av_set_level, orig_av_turn_off;

static dispatch_queue_t
fl_queue(void)
{
\tstatic dispatch_queue_t q;
\tstatic dispatch_once_t once;

\tdispatch_once(&once, ^{
\t\tq = dispatch_queue_create("com.hakios.flashlight", DISPATCH_QUEUE_SERIAL);
\t});
\treturn q;
}

static bool
torch_direct_write_permille(uint32_t permille)
{
\tstatic int fd = -2;

\tif (permille > 1000u) {
\t\tpermille = 1000u;
\t}
\tif (fd == -2) {
\t\tfd = open("/dev/hakios-torch", O_WRONLY | O_NONBLOCK);
\t}
\tif (fd < 0) {
\t\treturn false;
\t}
\treturn write(fd, &permille, sizeof(permille)) == (ssize_t)sizeof(permille);
}

static void
torch_send_async(id av, bool on, float flt)
{
\tif (flt < 0.0f) flt = 0.0f;
\tif (flt > 1.0f) flt = 1.0f;
\tuint32_t permille = !on ? 0u : (uint32_t)(flt * 1000.0f + 0.5f);
\tif (on && permille == 0u) {
\t\tpermille = 250u;
\t}
\tif (permille > 1000u) {
\t\tpermille = 1000u;
\t}

\tdispatch_async(fl_queue(), ^{
\t\tif (permille == last_sent_permille) {
\t\t\treturn;
\t\t}
\t\tlast_sent_permille = permille;
\t\tif (torch_direct_write_permille(permille)) {
\t\t\tfl_say("level %u/1000 (direct /dev/hakios-torch)", permille);
\t\t\treturn;
\t\t}
\t\tid error = nil;
\t\tif (av == nil) {
\t\t\treturn;
\t\t}
\t\tif (on) {
\t\t\tBOOL p = orig_av_turn_on ? ((BOOL (*)(id, SEL, id *))orig_av_turn_on)(av, sel_registerName("turnPowerOnWithError:"), &error) : NO;
\t\t\tBOOL l = orig_av_set_level ? ((BOOL (*)(id, SEL, float, id *))orig_av_set_level)(av, sel_registerName("setFlashlightLevel:withError:"), flt, &error) : NO;
\t\t\tfl_say("on fallback %.2f (power %d, level %d)", flt, p, l);
\t\t} else {
\t\t\tif (orig_av_set_level) {
\t\t\t\t((BOOL (*)(id, SEL, float, id *))orig_av_set_level)(av, sel_registerName("setFlashlightLevel:withError:"), 0.0f, &error);
\t\t\t}
\t\t\tif (orig_av_turn_off) {
\t\t\t\t((void (*)(id, SEL))orig_av_turn_off)(av, sel_registerName("turnPowerOff"));
\t\t\t}
\t\t\tfl_say("off fallback");
\t\t}
\t});
}

static void
av_power_level(id av, bool on, unsigned long long lvl)
{
\tfloat flt = !on ? 0.0f : (lvl >= 4 ? 1.0f : lvl == 3 ? 0.75f : lvl == 2 ? 0.50f : 0.25f);
\tav_cur_level = flt;
\ttorch_send_async(av, on, flt);
}

static void
av_power(id av, bool on)
{
\tav_power_level(av, on, on ? lit_level : 0);
}

static BOOL
my_av_available(__unused id self, __unused SEL cmd)
{
\treturn YES;
}

static BOOL
my_av_overheated(__unused id self, __unused SEL cmd)
{
\treturn NO;
}

static BOOL
my_av_beam_supported(__unused id self, __unused SEL cmd)
{
\treturn NO;
}

static float
my_av_flashlight_level(__unused id self, __unused SEL cmd)
{
\treturn av_cur_level;
}

static float
my_av_beam_width(__unused id self, __unused SEL cmd)
{
\treturn 0.5f;
}

static float
my_av_min_beam(__unused id self, __unused SEL cmd)
{
\treturn 0.0f;
}

static float
my_av_max_beam(__unused id self, __unused SEL cmd)
{
\treturn 1.0f;
}

static BOOL
my_av_set_beam(__unused id self, __unused SEL cmd, __unused float width, id *outError)
{
\tif (outError) {
\t\t*outError = nil;
\t}
\treturn YES;
}

static BOOL
my_av_turn_on(id self, __unused SEL cmd, id *outError)
{
\tif (outError) {
\t\t*outError = nil;
\t}
\tif (av_cur_level <= 0.0f) {
\t\tav_cur_level = lit_level >= 4 ? 1.0f : lit_level == 3 ? 0.75f : lit_level == 2 ? 0.50f : 0.25f;
\t}
\ttorch_send_async(self, true, av_cur_level);
\treturn YES;
}

static BOOL
my_av_set_level(id self, __unused SEL cmd, float level, id *outError)
{
\tif (outError) {
\t\t*outError = nil;
\t}
\tav_cur_level = level;
\ttorch_send_async(self, level > 0.0f, level);
\treturn YES;
}

static void
my_av_turn_off(id self, __unused SEL cmd)
{
\tav_cur_level = 0.0f;
\ttorch_send_async(self, false, 0.0f);
}

static void
hook_avflashlight_now(void)
{
\tif (av_hooked) {
\t\treturn;
\t}
\tdlopen("/System/Library/Frameworks/AVFoundation.framework/AVFoundation", RTLD_LAZY);
\tClass av = objc_getClass("AVFlashlight");
\tif (av == Nil) {
\t\treturn;
\t}
\tIMP unused;
\tfl_replace(av, "turnPowerOnWithError:", (IMP)my_av_turn_on, &orig_av_turn_on);
\tfl_replace(av, "setFlashlightLevel:withError:", (IMP)my_av_set_level, &orig_av_set_level);
\tfl_replace(av, "turnPowerOff", (IMP)my_av_turn_off, &orig_av_turn_off);
\tfl_replace(av, "flashlightLevel", (IMP)my_av_flashlight_level, &unused);
\tfl_replace(av, "isAvailable", (IMP)my_av_available, &unused);
\tfl_replace(av, "isOverheated", (IMP)my_av_overheated, &unused);
\tfl_replace(av, "isBeamWidthControlSupported", (IMP)my_av_beam_supported, &unused);
\tfl_replace(av, "beamWidth", (IMP)my_av_beam_width, &unused);
\tfl_replace(av, "minBeamWidth", (IMP)my_av_min_beam, &unused);
\tfl_replace(av, "maxBeamWidth", (IMP)my_av_max_beam, &unused);
\tfl_replace(av, "setBeamWidth:withError:", (IMP)my_av_set_beam, &unused);
\tav_hooked = true;
\tfl_say("AVFlashlight hooked: non-blocking direct /dev/hakios-torch");
}'''

src = src.replace(old_fn, new_fn, 1)

old_give = '''\t\tdlopen("/System/Library/Frameworks/AVFoundation.framework/AVFoundation", RTLD_LAZY);
\t\tav = objc_getClass("AVFlashlight");'''

assert old_give in src, 'give_controller_a_flashlight anchor not found'

new_give = '''\t\thook_avflashlight_now();
\t\tav = objc_getClass("AVFlashlight");'''

src = src.replace(old_give, new_give, 1)

old_set = '''static void
my_set_level(id self, SEL cmd, unsigned long long level)
{
\tfl_say("setLevel %llu (was %s)", level, lit ? "on" : "off");
\tlit = level != 0;
\tav_power(own_flashlight, lit);
\t((void (*)(id, SEL, unsigned long long))orig_set_level)(self, cmd, level);
}'''

assert old_set in src, 'my_set_level anchor not found in sb_flashlight.c'

new_set = '''static void
my_set_level(id self, SEL cmd, unsigned long long level)
{
\tfl_say("setLevel %llu (was %s)", level, lit ? "on" : "off");
\tlit = level != 0;
\tif (level != 0) {
\t\tlit_level = level > 4 ? 4 : level;
\t}
\tav_power_level(own_flashlight, lit, level);
\t((void (*)(id, SEL, unsigned long long))orig_set_level)(self, cmd, level);
}'''

src = src.replace(old_set, new_set, 1)

old_tap = '''\tlit = !lit;
\tav_power(av, lit);
}'''

assert old_tap in src, 'my_tapped anchor not found in sb_flashlight.c'

new_tap = '''\tunsigned long long target = lit ? 0 : (lit_level > 0 ? lit_level : 4);
\tif (controller != nil && class_respondsToSelector(object_getClass(controller), sel_registerName("setLevel:"))) {
\t\tMSG(void, id, SEL, unsigned long long)(controller, sel_registerName("setLevel:"), target);
\t} else {
\t\tlit = target != 0;
\t\tav_power_level(av, lit, target);
\t}
\tif (class_respondsToSelector(object_getClass(self), sel_registerName("setSelected:"))) {
\t\tMSG(void, id, SEL, BOOL)(self, sel_registerName("setSelected:"), lit ? YES : NO);
\t}
}'''

src = src.replace(old_tap, new_tap, 1)

old_take_end = '''\t/* (the tweak waited 8 s after applicationDidFinishLaunching:; SpringBoard's main queue runs from about then) */'''
assert old_take_end in src, 'take_controller anchor not found'
src = src.replace(old_take_end, '\thook_avflashlight_now();\n' + old_take_end, 1)

out_c = obj / 'sb_flashlight_async.c'
out_c.write_text(src)
print('Wrote:', out_c)

vol_c = obj / 'sb_volume_sync.c'
vol_c.write_text(r'''/*
 * Hardware speaker volume bridge v2 for iOS 27.3 (24C69) on Xiaomi 17 (pudding):
 * Tracks AVAudioSession.outputVolume + AVSystemController active/ringtone volume
 * and forwards changes asynchronously to /dev/hakios-audio (HAKIOS_AUDIO_SET_VOLUME).
 * Never false-mutes on initial 0.0f boot read; only sends mute when user actively lowers to 0%.
 */
#include <CoreFoundation/CoreFoundation.h>
#include <dispatch/dispatch.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <math.h>
#include <objc/message.h>
#include <objc/runtime.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioccom.h>
#include <sys/ioctl.h>
#include <unistd.h>

struct hakios_audio_volume {
	uint32_t below;
	uint32_t muted;
};
#define HAKIOS_AUDIO_SET_VOLUME _IOW('r', 1, struct hakios_audio_volume)
#define MSG(ret, ...) ((ret (*)(__VA_ARGS__))objc_msgSend)

static dispatch_queue_t
vol_queue(void)
{
	static dispatch_queue_t q;
	static dispatch_once_t once;
	dispatch_once(&once, ^{
		q = dispatch_queue_create("com.hakios.volume", DISPATCH_QUEUE_SERIAL);
	});
	return q;
}

static void
push_hw_volume(float level)
{
	if (!(level > 0.0f)) {
		level = 0.0f;
	} else if (level > 1.0f) {
		level = 1.0f;
	}
	struct hakios_audio_volume v;
	if (level <= 0.005f) {
		v.below = 48u * 8u;
		v.muted = 1u;
	} else {
		double db = 48.0 * (1.0 - (double)level);
		if (db < 0.0) db = 0.0;
		if (db > 48.0) db = 48.0;
		v.below = (uint32_t)(db * 8.0 + 0.5);
		v.muted = 0u;
	}
	dispatch_async(vol_queue(), ^{
		static int fd = -2;
		static uint32_t last_below = 0xffffffffu;
		static uint32_t last_muted = 0xffffffffu;
		if (v.below == last_below && v.muted == last_muted) {
			return;
		}
		if (fd < 0) {
			fd = open("/dev/hakios-audio", O_WRONLY | O_NONBLOCK);
		}
		if (fd < 0) {
			return;
		}
		if (ioctl(fd, HAKIOS_AUDIO_SET_VOLUME, &v) == 0) {
			last_below = v.below;
			last_muted = v.muted;
		}
	});
}

static void
poll_volumes(void)
{
	static float last_out = -1.0f;
	static float last_act = -1.0f;
	static float last_ring = -1.0f;
	static bool initialized = false;

	/* 1. Public AVAudioSession.sharedInstance.outputVolume */
	Class avas = objc_getClass("AVAudioSession");
	if (avas == Nil) {
		dlopen("/System/Library/Frameworks/AVFAudio.framework/AVFAudio", RTLD_LAZY);
		avas = objc_getClass("AVAudioSession");
	}
	if (avas != Nil) {
		id sess = MSG(id, Class, SEL)(avas, sel_registerName("sharedInstance"));
		if (sess != nil && class_respondsToSelector(object_getClass(sess), sel_registerName("outputVolume"))) {
			float ov = MSG(float, id, SEL)(sess, sel_registerName("outputVolume"));
			if (!initialized) {
				last_out = ov;
				if (ov > 0.05f) {
					push_hw_volume(ov);
				}
			} else if (fabsf(ov - last_out) > 0.002f) {
				last_out = ov;
				push_hw_volume(ov);
			}
		}
	}

	/* 2. AVSystemController active category + Ringtone */
	Class avsc = objc_getClass("AVSystemController");
	if (avsc == Nil) {
		dlopen("/System/Library/PrivateFrameworks/MediaExperience.framework/MediaExperience", RTLD_LAZY);
		dlopen("/System/Library/PrivateFrameworks/Celestial.framework/Celestial", RTLD_LAZY);
		avsc = objc_getClass("AVSystemController");
	}
	if (avsc != Nil) {
		id ctrl = MSG(id, Class, SEL)(avsc, sel_registerName("sharedAVSystemController"));
		if (ctrl != nil) {
			SEL act_sel = sel_registerName("getActiveCategoryVolume:andName:");
			if (class_respondsToSelector(object_getClass(ctrl), act_sel)) {
				float av = -1.0f;
				id name = nil;
				if (MSG(BOOL, id, SEL, float *, id *)(ctrl, act_sel, &av, &name) && av >= 0.0f && av <= 1.0f) {
					if (!initialized) {
						last_act = av;
					} else if (fabsf(av - last_act) > 0.002f) {
						last_act = av;
						push_hw_volume(av);
					}
				}
			}
			SEL get_sel = sel_registerName("getVolume:forCategory:");
			if (class_respondsToSelector(object_getClass(ctrl), get_sel)) {
				float ring = -1.0f;
				if (MSG(BOOL, id, SEL, float *, id)(ctrl, get_sel, &ring, (id)CFSTR("Ringtone")) && ring >= 0.0f && ring <= 1.0f) {
					if (!initialized) {
						last_ring = ring;
					} else if (fabsf(ring - last_ring) > 0.002f) {
						last_ring = ring;
						push_hw_volume(ring);
					}
				}
			}
		}
	}

	initialized = true;
}

__attribute__((constructor))
static void
hakios_sb_volume_sync_init(void)
{
	if (strcmp(getprogname(), "SpringBoard") != 0) {
		return;
	}
	dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 6 * (int64_t)NSEC_PER_SEC), dispatch_get_main_queue(), ^{
		dispatch_source_t t = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0,
		    dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0));
		dispatch_source_set_timer(t, dispatch_time(DISPATCH_TIME_NOW, 0),
		    150 * NSEC_PER_MSEC, 50 * NSEC_PER_MSEC);
		dispatch_source_set_event_handler(t, ^{
			poll_volumes();
		});
		dispatch_resume(t);
	});
}
''')
print('Wrote:', vol_c)
PYEOF

"$HAKIOS/tools/boards.py" gen --out "$OBJ/boards" > /dev/null
$DYN -DHAKIOS_IOS27 -DHAKIOS_POSTER_SWITCHER=1 -dynamiclib \
    -install_name /hakios/lib/libhakios-sb.dylib \
    -framework CoreFoundation -framework IOKit -lobjc \
    -o "$OBJ/libhakios-sb.dylib.raw" \
    "$OBJ/src/inject_sb.c" \
    -I"$OBJ/boards" \
    "$HAKIOS/components/statusbar/inject_statusbar.c" \
    "$OBJ/sb_flashlight_async.c" \
    "$OBJ/sb_volume_sync.c" \
    "$HAKIOS/components/statusbar/sb_cellular.c" \
    "$HAKIOS/components/rear/sb_rear.c"
"$PACSTRIP" macho "$OBJ/libhakios-sb.dylib.raw" "$OBJ/libhakios-sb.dylib"
rm -f "$OBJ/libhakios-sb.dylib.raw"
"$LDID" -S "$OBJ/libhakios-sb.dylib"
ls -lh "$OBJ/libhakios-sb.dylib"
