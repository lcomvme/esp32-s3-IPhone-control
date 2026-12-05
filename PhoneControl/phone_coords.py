"""iPhone 13 mini AirPlay geometry. All pixel boxes use exclusive right/bottom."""

import math


def _pixel_box(box):
    left, top, right, bottom = box
    if (any(type(edge) is not int for edge in box) or left < 0 or top < 0
            or right <= left or bottom <= top):
        raise ValueError(f"Invalid pixel box: {box}")
    return left, top, right, bottom


def viewport(frame, orientation="auto"):
    """Return the centered aspect-fit iPhone video box inside the Win32 client.

    Auto assumes the receiver has sized its client to match the stream. Other
    client shapes can contain either orientation with black bars. In that case
    the caller must specify the orientation shown in the screenshot.
    """
    left, top, right, bottom = _pixel_box(frame.client)
    if right > frame.width or bottom > frame.height:
        raise ValueError("Client lies outside the captured frame")
    width, height = right - left, bottom - top
    if orientation == "auto":
        # Permit 2 px on the shorter edge for rounded window/decoder dimensions.
        if min(width, height) <= 4:
            raise ValueError("Client is too small to infer orientation")
        if abs(width - height * 1080 / 2340) <= 2:
            orientation = "portrait"
        elif abs(height - width * 1080 / 2340) <= 2:
            orientation = "landscape"
        else:
            raise ValueError("Client aspect is ambiguous; select portrait or landscape")
    if orientation not in ("portrait", "landscape"):
        raise ValueError("Orientation must be auto, portrait, or landscape")
    native_width, native_height = (1080, 2340) if orientation == "portrait" else (2340, 1080)
    if width * native_height <= height * native_width:
        view_width = width
        view_height = max(1, (width * native_height + native_width // 2) // native_width)
    else:
        view_height = height
        view_width = max(1, (height * native_width + native_height // 2) // native_height)
    x = left + (width - view_width) // 2
    y = top + (height - view_height) // 2
    return x, y, x + view_width, y + view_height


def to_window(box, x, y, space="normalized"):
    """Map a point in the displayed viewport to a pixel in the whole window.

    Pixel inputs are integer pixel indices in the actual viewport crop. Scaled
    points range from 0 to 1 or 1000 inclusively; their endpoints designate the
    first and last pixel centers. Never project a point into the window chrome.
    """
    left, top, right, bottom = _pixel_box(box)
    width, height = right - left, bottom - top
    if space == "pixels":
        if type(x) is not int or type(y) is not int or not (0 <= x < width and 0 <= y < height):
            raise ValueError("Viewport pixel coordinates must be integer indices inside the crop")
        return left + x, top + y
    if space not in ("normalized", "1000"):
        raise ValueError("Coordinate space must be pixels, normalized, or 1000")
    scale = 1 if space == "normalized" else 1000
    if any(type(value) not in (float, int) or not (0 <= value <= scale) for value in (x, y)):
        raise ValueError(f"Viewport point must contain finite numbers between 0 and {scale}")
    return (left + math.floor((x / scale) * (width - 1) + 0.5),
            top + math.floor((y / scale) * (height - 1) + 0.5))


def box_from_window(view, window_box, space="pixels"):
    """Map a contained window box to viewport coordinates, preserving edge semantics.

    Scaled right/bottom edges reach 1 or 1000 at the outer viewport boundary;
    divide edges by width/height, unlike the point-center convention above.
    """
    left, top, right, bottom = _pixel_box(view)
    x0, y0, x1, y1 = _pixel_box(window_box)
    if x0 < left or y0 < top or x1 > right or y1 > bottom:
        raise ValueError("Window box lies outside the phone viewport")
    x0, y0, x1, y1 = x0-left, y0-top, x1-left, y1-top
    if space == "pixels":
        return x0, y0, x1, y1
    if space not in ("normalized", "1000"):
        raise ValueError("Coordinate space must be pixels, normalized, or 1000")
    scale = 1 if space == "normalized" else 1000
    width, height = right - left, bottom - top
    return (x0 / width * scale, y0 / height * scale,
            x1 / width * scale, y1 / height * scale)
