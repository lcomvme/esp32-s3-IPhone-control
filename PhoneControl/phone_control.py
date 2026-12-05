"""Move the BLE pointer using current AirPlay frames, or locate a visible text label."""
import argparse
from contextlib import ExitStack
import json
import math
from pathlib import Path
import time

from phone_frame import PhoneWindow
from phone_labels import LabelReader
from phone_pointer import Pointer, same_geometry
from phone_serial import Bridge


def settled_after(window, before, timeout=2.2):
    """Wait for a UI response, then two similar frames; never retry a click."""
    end = time.perf_counter() + timeout
    previous = before
    quiet_since = None
    frame = before
    while time.perf_counter() < end:
        time.sleep(.07)
        frame = window.capture()
        same_geometry(before, frame)
        # Pointer movement and encoding noise can affect a small area before
        # the actual navigation appears on the AirPlay stream.
        changed = before.changed_fraction(frame, step=4, threshold=25) > .012
        if changed and previous.changed_fraction(frame, step=4) < .001:
            if quiet_since is not None and time.perf_counter() - quiet_since >= .14:
                return frame, True
            if quiet_since is None:
                quiet_since = time.perf_counter()
        else:
            quiet_since = None
        previous = frame
    return frame, False


def bounds(value):
    try:
        x,y,w,h = map(int,value.split(','))
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use x,y,width,height") from exc
    if min(x,y)<0 or min(w,h)<1:
        raise argparse.ArgumentTypeError("Invalid region")
    return x,y,x+w,y+h


def center(box):
    return ((box[0]+box[2])//2, (box[1]+box[3])//2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--x', type=int)
    parser.add_argument('--y', type=int)
    parser.add_argument('--label', help='Locate a unique visible Chinese or Latin label')
    parser.add_argument('--region', type=bounds, help='Limit OCR to x,y,width,height')
    parser.add_argument('--find-only', action='store_true', help='Read label, leave pointer still')
    parser.add_argument('--click', action='store_true')
    parser.add_argument('--text')
    parser.add_argument('--key', choices=['enter','backspace','tab','esc'])
    parser.add_argument('--capture', type=Path, help='Save the resulting window image')
    parser.add_argument('--port', default='COM6')
    args = parser.parse_args()
    if (args.x is None) != (args.y is None):
        parser.error('Supply both --x and --y')
    if args.label and args.x is not None:
        parser.error('Choose coordinates or a label')
    if (args.find_only or args.region) and not args.label:
        parser.error('--find-only and --region require a label')
    if args.find_only and (args.click or args.text is not None or args.key):
        parser.error('--find-only cannot send input')
    if not (args.x is not None or args.label or args.click or args.text is not None or args.key or args.capture):
        parser.error('Specify an operation')
    start = time.perf_counter()
    report = {}
    with ExitStack() as resources:
        window = PhoneWindow()
        window.restore_if_minimized()
        initial = window.capture()
        frame = initial
        target = None
        if args.label:
            reader = resources.enter_context(LabelReader())
            search_region = args.region or initial.client
            boxes = reader.find(initial, args.label, search_region)
            report['matches'] = boxes
            if not args.find_only:
                if len(boxes) != 1:
                    raise RuntimeError(f"Expected one visible match; found {len(boxes)}")
                target = center(boxes[0])
        elif args.x is not None:
            target = args.x,args.y
        if target or args.click or args.text is not None or args.key:
            bridge = resources.enter_context(Bridge(args.port))
            if target:
                pointer = Pointer(window, bridge)
                tolerance = 4
                if args.label:
                    box = boxes[0]
                    tolerance = max(1,min(4,(box[2]-box[0]-2)//2,(box[3]-box[1]-2)//2))
                observation = pointer.position(*target, tolerance=tolerance)
                frame = observation.frame
                same_geometry(initial, frame)
                if initial.changed_fraction(frame, step=4) > .035:
                    raise RuntimeError("Phone screen changed during movement. Inspect the new frame.")
                if args.label and args.click:
                    # Check again at the final position, in the original search region.
                    current_boxes = reader.find(window.capture(), args.label, search_region)
                    if len(current_boxes) != 1 or math.dist(center(current_boxes[0]),target)>tolerance:
                        raise RuntimeError("Label moved or became unreadable before clicking")
                if not pointer.confirm(target,tolerance):
                    raise RuntimeError("Final pointer location could not be confirmed")
                report.update(target=target, position=observation.position,
                              error_px=round(math.dist(observation.position,target),2))
            if args.click:
                bridge.click()
                bridge.barrier()
                report['click_sent'] = True
                if args.text is not None or args.key or args.capture:
                    frame, report['click_change_observed'] = settled_after(window,frame)
            if args.text is not None:
                bridge.type_text(args.text)
            if args.key:
                bridge.key(args.key)
                bridge.barrier()
            if args.capture and (args.text is not None or args.key):
                frame, report['input_change_observed'] = settled_after(window,frame)
        if args.capture:
            frame.save(args.capture)
    report['elapsed_ms'] = round((time.perf_counter()-start)*1000)
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
