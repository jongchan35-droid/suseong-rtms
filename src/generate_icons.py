from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

ICON_SIZES = (180, 192, 512)


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _encode_rgba_png(width: int, height: int, rgba_rows: list[bytes]) -> bytes:
    raw = b"".join(b"\x00" + row for row in rgba_rows)
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, level=9))
        + _png_chunk(b"IEND", b"")
    )


def _dist_point_to_segment(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> float:
    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _sample_icon_pixel(u: float, v: float) -> tuple[float, float, float, float]:
    """정규화 좌표 (u, v) ∈ [0, 1]에서 건물+상승차트 모티프 아이콘 RGBA를 계산한다.

    iOS apple-touch-icon은 투명 배경을 검정으로 채우므로 불투명(alpha=255) 풀블리드 배경을 사용한다.
    """
    # 배경: 깊은 로열 블루 → 인디고 대각선 그라데이션
    g = max(0.0, min(1.0, 0.55 * u + 0.45 * v))
    bg_r = 22.0 + (37.0 - 22.0) * (1.0 - g) + 8.0 * g
    bg_g = 72.0 + (122.0 - 72.0) * (1.0 - g) - 10.0 * g
    bg_b = 185.0 + (235.0 - 185.0) * (1.0 - g) - 20.0 * g

    # 미세한 상단 하이라이트 광원
    radial = math.hypot(u - 0.25, v - 0.18)
    glow = max(0.0, 1.0 - radial * 1.45)
    r = min(255.0, bg_r + glow * 28.0)
    gr = min(255.0, bg_g + glow * 34.0)
    b = min(255.0, bg_b + glow * 26.0)

    # 하단 기준선 (지반선)
    if 0.77 <= v <= 0.805 and 0.14 <= u <= 0.86:
        return (226.0, 238.0, 255.0, 255.0)

    # 아파트 3개 동 실루엣 (좌/중/우)
    buildings = [
        (0.18, 0.35, 0.46, 0.77, (219.0, 234.0, 254.0)),  # 좌측 동
        (0.39, 0.59, 0.31, 0.77, (255.0, 255.0, 255.0)),  # 중앙 주동
        (0.63, 0.81, 0.40, 0.77, (226.0, 239.0, 255.0)),  # 우측 동
    ]

    in_building = False
    for x0, x1, y0, y1, col in buildings:
        if x0 <= u <= x1 and y0 <= v <= y1:
            r, gr, b = col
            in_building = True

            # 창문 격자
            cols = 3 if (x1 - x0) > 0.18 else 2
            rows = 4 if (y1 - y0) > 0.38 else 3
            pad_x = 0.032
            pad_y = 0.045
            inner_w = (x1 - x0) - 2 * pad_x
            inner_h = (y1 - y0) - 2 * pad_y
            if x0 + pad_x <= u <= x1 - pad_x and y0 + pad_y <= v <= y1 - pad_y:
                cell_x = ((u - (x0 + pad_x)) / inner_w) * cols
                cell_y = ((v - (y0 + pad_y)) / inner_h) * rows
                fx = cell_x - math.floor(cell_x)
                fy = cell_y - math.floor(cell_y)
                if 0.20 <= fx <= 0.80 and 0.22 <= fy <= 0.78:
                    r, gr, b = (45.0, 108.0, 223.0)
            break

    # 상승 실거래 추이 라인 + 강조 노드 (에메랄드/민트 계열)
    segments = [
        (0.16, 0.34, 0.40, 0.25),
        (0.40, 0.25, 0.60, 0.29),
        (0.60, 0.29, 0.83, 0.16),
    ]
    min_seg_dist = min(
        _dist_point_to_segment(u, v, ax, ay, bx, by) for ax, ay, bx, by in segments
    )
    if min_seg_dist <= 0.023:
        return (52.0, 211.0, 153.0, 255.0)
    if min_seg_dist <= 0.033 and not in_building:
        # 부드러운 외곽 글로우
        alpha = max(0.0, 1.0 - (min_seg_dist - 0.023) / 0.010) * 0.45
        r = r * (1.0 - alpha) + 52.0 * alpha
        gr = gr * (1.0 - alpha) + 211.0 * alpha
        b = b * (1.0 - alpha) + 153.0 * alpha

    # 추이 꼭짓점 포인트 (마지막 신고가 점은 골드/앰버 강조)
    nodes = [
        (0.16, 0.34, 0.030, (167.0, 243.0, 208.0)),
        (0.40, 0.25, 0.030, (167.0, 243.0, 208.0)),
        (0.60, 0.29, 0.030, (167.0, 243.0, 208.0)),
        (0.83, 0.16, 0.042, (251.0, 191.0, 36.0)),
    ]
    for nx, ny, radius, ncol in nodes:
        d = math.hypot(u - nx, v - ny)
        if d <= radius:
            return (ncol[0], ncol[1], ncol[2], 255.0)
        if d <= radius + 0.012:
            return (255.0, 255.0, 255.0, 255.0)

    return (r, gr, b, 255.0)


def render_icon_png(size: int) -> bytes:
    """2x2 슈퍼샘플링 안티앨리어싱으로 지정 크기의 PNG 바이트를 생성한다."""
    rows: list[bytes] = []
    offsets = (0.25, 0.75)

    for y in range(size):
        row = bytearray(size * 4)
        for x in range(size):
            sr = sg = sb = sa = 0.0
            for oy in offsets:
                v = (y + oy) / size
                for ox in offsets:
                    u = (x + ox) / size
                    pr, pg, pb, pa = _sample_icon_pixel(u, v)
                    sr += pr
                    sg += pg
                    sb += pb
                    sa += pa
            idx = x * 4
            row[idx] = int(sr * 0.25)
            row[idx + 1] = int(sg * 0.25)
            row[idx + 2] = int(sb * 0.25)
            row[idx + 3] = int(sa * 0.25)
        rows.append(bytes(row))

    return _encode_rgba_png(size, size, rows)


def generate_pwa_icons(icons_dir: Path, *, overwrite: bool = False) -> list[Path]:
    """docs/icons/ 아래에 180x180, 192x192, 512x512 PNG 아이콘을 생성한다."""
    icons_dir.mkdir(parents=True, exist_ok=True)
    generated: list[Path] = []
    for size in ICON_SIZES:
        out_path = icons_dir / f"icon-{size}.png"
        if overwrite or not out_path.exists():
            out_path.write_bytes(render_icon_png(size))
        generated.append(out_path)
    return generated


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    paths = generate_pwa_icons(project_root / "docs" / "icons", overwrite=True)
    for p in paths:
        print(f"생성 완료: {p}")
