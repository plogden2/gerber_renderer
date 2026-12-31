/* Zero-dependency native C11 2D Gerber layer rasterizer & Cook-Torrance GGX PBR 3D renderer */
#ifndef GERBER_FAST_3D_H
#define GERBER_FAST_3D_H

#include "_fast_core.h"

static inline float f32_clamp(float v, float lo, float hi) {
    return v < lo ? lo : (v > hi ? hi : v);
}

static inline float f32_lerp(float a, float b, float t) {
    return a + (b - a) * t;
}

static inline uint8_t f32_to_u8(float v) {
    if (v <= 0.0f) return 0;
    if (v >= 1.0f) return 255;
    return (uint8_t)(v * 255.0f + 0.5f);
}

/* ============================================================================
 * PART 1: FAST ANTI-ALIASED 2D GERBER LAYER MASK RASTERIZER
 * ============================================================================ */

static inline void mask_blend_px(uint8_t *buf, int idx, float cov, int is_dark) {
    if (cov <= 0.0f) return;
    if (cov >= 1.0f) {
        buf[idx] = is_dark ? 255 : 0;
        return;
    }
    uint8_t c8 = (uint8_t)(cov * 255.0f + 0.5f);
    if (is_dark) {
        if (c8 > buf[idx]) buf[idx] = c8;
    } else {
        uint32_t inv = 255u - (uint32_t)c8;
        buf[idx] = (uint8_t)(((uint32_t)buf[idx] * inv + 127u) / 255u);
    }
}

static inline float sdf_box(float px, float py, float hw, float hh) {
    float dx = fabsf(px) - hw;
    float dy = fabsf(py) - hh;
    float mx = dx > 0.0f ? dx : 0.0f;
    float my = dy > 0.0f ? dy : 0.0f;
    float out_d = sqrtf(mx * mx + my * my);
    float in_d = dx > dy ? dx : dy;
    return out_d + (in_d < 0.0f ? in_d : 0.0f);
}

static inline float sdf_segment(float px, float py, float x1, float y1, float x2, float y2) {
    float vx = x2 - x1, vy = y2 - y1;
    float wx = px - x1, wy = py - y1;
    float vv = vx * vx + vy * vy;
    float t = vv > 1e-12f ? (wx * vx + wy * vy) / vv : 0.0f;
    t = f32_clamp(t, 0.0f, 1.0f);
    float dx = wx - t * vx, dy = wy - t * vy;
    return sqrtf(dx * dx + dy * dy);
}

static inline float sdf_hole_local(float lx, float ly, float hw, float hh) {
    if (hw <= 1e-6f) return 1e9f;
    if (hh > 1e-6f) return sdf_box(lx, ly, 0.5f * hw, 0.5f * hh);
    return sqrtf(lx * lx + ly * ly) - 0.5f * hw;
}

typedef struct {
    float x0, y0, x1, y1;
    int dir;
} ScanEdge;

/* 2x2 supersampled scanline polygon rasterizer (exact nonzero winding rule) */
static void rast_polygon_pts(
    uint8_t *mask, int tw, int th,
    double min_x, double min_y, double inv_dx, double inv_dy,
    const Pt2D *pts, uint32_t npts,
    int is_dark,
    int has_hole, double hcx, double hcy, double hw, double hh, double hrot
) {
    if (npts < 3) return;
    double py_min = pts[0].y, py_max = pts[0].y;
    double px_min = pts[0].x, px_max = pts[0].x;
    for (uint32_t i = 1; i < npts; i++) {
        if (pts[i].x < px_min) px_min = pts[i].x;
        if (pts[i].x > px_max) px_max = pts[i].x;
        if (pts[i].y < py_min) py_min = pts[i].y;
        if (pts[i].y > py_max) py_max = pts[i].y;
    }
    int iy0 = (int)floor((py_min - min_y) * inv_dy) - 1;
    int iy1 = (int)ceil((py_max - min_y) * inv_dy) + 1;
    int ix0 = (int)floor((px_min - min_x) * inv_dx) - 1;
    int ix1 = (int)ceil((px_max - min_x) * inv_dx) + 1;
    if (iy1 < 0 || iy0 >= th || ix1 < 0 || ix0 >= tw) return;
    if (iy0 < 0) iy0 = 0;
    if (iy1 >= th) iy1 = th - 1;
    if (ix0 < 0) ix0 = 0;
    if (ix1 >= tw) ix1 = tw - 1;

    ScanEdge *edges = (ScanEdge *)malloc((size_t)npts * sizeof(ScanEdge));
    uint32_t nedges = 0;
    for (uint32_t i = 0; i < npts; i++) {
        uint32_t j = (i + 1 < npts) ? (i + 1) : 0;
        float x0 = (float)((pts[i].x - min_x) * inv_dx);
        float y0 = (float)((pts[i].y - min_y) * inv_dy);
        float x1 = (float)((pts[j].x - min_x) * inv_dx);
        float y1 = (float)((pts[j].y - min_y) * inv_dy);
        if (fabsf(y1 - y0) < 1e-6f) continue;
        if (y0 < y1) {
            edges[nedges++] = (ScanEdge){x0, y0, x1, y1, 1};
        } else {
            edges[nedges++] = (ScanEdge){x1, y1, x0, y0, -1};
        }
    }
    if (nedges == 0) { free(edges); return; }

    typedef struct { float x; int dir; } Cross;
    uint32_t cross_cap = nedges + 8;
    Cross *cross = (Cross *)malloc((size_t)cross_cap * sizeof(Cross));
    int span_w = ix1 - ix0 + 1;
    uint8_t *row_cov = (uint8_t *)malloc((size_t)span_w);

    float hco = 1.0f, hsi = 0.0f;
    float hcx_f = (float)hcx, hcy_f = (float)hcy, hw_f = (float)hw, hh_f = (float)hh;
    float dx_mm = (float)(1.0 / inv_dx), dy_mm = (float)(1.0 / inv_dy);
    if (has_hole && hh > 1e-6 && fabs(hrot) > 1e-6) {
        float rad = (float)(-hrot * GF_DEG2RAD);
        hco = cosf(rad); hsi = sinf(rad);
    }

    static const float sub_y[2] = {0.25f, 0.75f};
    static const float sub_x[2] = {0.25f, 0.75f};

    for (int iy = iy0; iy <= iy1; iy++) {
        memset(row_cov, 0, (size_t)span_w);
        for (int sy = 0; sy < 2; sy++) {
            float fy = (float)iy + sub_y[sy];
            uint32_t nc = 0;
            for (uint32_t e = 0; e < nedges; e++) {
                if (fy >= edges[e].y0 && fy < edges[e].y1) {
                    float t = (fy - edges[e].y0) / (edges[e].y1 - edges[e].y0);
                    cross[nc].x = edges[e].x0 + t * (edges[e].x1 - edges[e].x0);
                    cross[nc].dir = edges[e].dir;
                    nc++;
                }
            }
            if (nc < 2) continue;
            /* Insertion sort crossings (typically 2-12 crossings per scanline -> blazing fast) */
            for (uint32_t a = 1; a < nc; a++) {
                Cross key = cross[a];
                uint32_t b = a;
                while (b > 0 && cross[b - 1].x > key.x) {
                    cross[b] = cross[b - 1];
                    b--;
                }
                cross[b] = key;
            }
            int wind = 0;
            for (uint32_t k = 0; k + 1 < nc; k++) {
                wind += cross[k].dir;
                if (wind != 0) {
                    float xa = cross[k].x;
                    float xb = cross[k + 1].x;
                    int c0 = (int)floorf(xa);
                    int c1 = (int)ceilf(xb);
                    if (c1 < ix0 || c0 > ix1) continue;
                    if (c0 < ix0) c0 = ix0;
                    if (c1 > ix1) c1 = ix1;
                    for (int ix = c0; ix <= c1; ix++) {
                        uint8_t add = 0;
                        float fx0 = (float)ix + sub_x[0];
                        float fx1 = (float)ix + sub_x[1];
                        if (fx0 >= xa && fx0 < xb) add++;
                        if (fx1 >= xa && fx1 < xb) add++;
                        row_cov[ix - ix0] += add;
                    }
                }
            }
        }
        uint8_t *dst = mask + (size_t)iy * (size_t)tw;
        for (int ix = ix0; ix <= ix1; ix++) {
            uint8_t c4 = row_cov[ix - ix0];
            if (c4 == 0) continue;
            float cov = (float)c4 * 0.25f;
            if (has_hole) {
                float wx = (float)min_x + ((float)ix + 0.5f) * dx_mm - hcx_f;
                float wy = (float)min_y + ((float)iy + 0.5f) * dy_mm - hcy_f;
                float lx = wx * hco - wy * hsi;
                float ly = wx * hsi + wy * hco;
                float hd = sdf_hole_local(lx, ly, hw_f, hh_f);
                float hcov = f32_clamp(0.5f + hd / dx_mm, 0.0f, 1.0f);
                cov *= hcov;
            }
            mask_blend_px(dst, ix, cov, is_dark);
        }
    }

    free(row_cov);
    free(cross);
    free(edges);
}

static void rast_ops_into_mask(
    const FastLayer *L,
    const FastOp *ops, uint32_t nops,
    uint8_t *mask, int tw, int th,
    double min_x, double min_y, double w_mm, double h_mm,
    int invert_pol
) {
    double inv_dx = (double)tw / w_mm;
    double inv_dy = (double)th / h_mm;
    float px_mm = (float)(w_mm / (double)tw);
    float inv_px_mm = 1.0f / (px_mm > 1e-9f ? px_mm : 1e-9f);

    for (uint32_t i = 0; i < nops; i++) {
        const FastOp *op = &ops[i];
        int is_dark = invert_pol ? (op->pol == 0) : (op->pol != 0);

        if (op->kind == OP_LINE) {
            float x1 = (float)op->d0, y1 = (float)op->d1;
            float x2 = (float)op->d2, y2 = (float)op->d3;
            float r = 0.5f * (float)op->d4;
            if (r <= 1e-6f) continue;
            double bx0 = (x1 < x2 ? x1 : x2) - r - px_mm;
            double bx1 = (x1 > x2 ? x1 : x2) + r + px_mm;
            double by0 = (y1 < y2 ? y1 : y2) - r - px_mm;
            double by1 = (y1 > y2 ? y1 : y2) + r + px_mm;
            int ix0 = (int)floor((bx0 - min_x) * inv_dx);
            int ix1 = (int)ceil((bx1 - min_x) * inv_dx);
            int iy0 = (int)floor((by0 - min_y) * inv_dy);
            int iy1 = (int)ceil((by1 - min_y) * inv_dy);
            if (ix1 < 0 || ix0 >= tw || iy1 < 0 || iy0 >= th) continue;
            if (ix0 < 0) ix0 = 0; if (ix1 >= tw) ix1 = tw - 1;
            if (iy0 < 0) iy0 = 0; if (iy1 >= th) iy1 = th - 1;
            for (int iy = iy0; iy <= iy1; iy++) {
                float wy = (float)(min_y + ((double)iy + 0.5) / inv_dy);
                uint8_t *row = mask + (size_t)iy * (size_t)tw;
                for (int ix = ix0; ix <= ix1; ix++) {
                    float wx = (float)(min_x + ((double)ix + 0.5) / inv_dx);
                    float d = sdf_segment(wx, wy, x1, y1, x2, y2) - r;
                    float cov = f32_clamp(0.5f - d * inv_px_mm, 0.0f, 1.0f);
                    if (cov > 0.0f) mask_blend_px(row, ix, cov, is_dark);
                }
            }
        } else if (op->kind == OP_ARC) {
            double x1 = op->d0, y1 = op->d1, x2 = op->d2, y2 = op->d3;
            double cx = op->d4, cy = op->d5, rad = op->d6;
            float hr = 0.5f * (float)op->d7;
            if (hr <= 1e-6f) continue;
            int cw = (op->flags & ARC_CW) != 0, full = (op->flags & ARC_FULL) != 0;
            double a1 = atan2(y1 - cy, x1 - cx);
            double sw = arc_sweep_c(x1, y1, x2, y2, cx, cy, cw, full);
            int segs = (int)ceil(sw / (M_PI / 24.0));
            if (segs < 4) segs = 4;
            if (segs > 144) segs = 144;
            double px = x1, py = y1;
            for (int k = 1; k <= segs; k++) {
                double qx, qy;
                if (k == segs && !full) { qx = x2; qy = y2; }
                else {
                    double ang = cw ? (a1 - sw * k / segs) : (a1 + sw * k / segs);
                    qx = cx + rad * cos(ang); qy = cy + rad * sin(ang);
                }
                double bx0 = (px < qx ? px : qx) - hr - px_mm;
                double bx1 = (px > qx ? px : qx) + hr + px_mm;
                double by0 = (py < qy ? py : qy) - hr - px_mm;
                double by1 = (py > qy ? py : qy) + hr + px_mm;
                int ix0 = (int)floor((bx0 - min_x) * inv_dx);
                int ix1 = (int)ceil((bx1 - min_x) * inv_dx);
                int iy0 = (int)floor((by0 - min_y) * inv_dy);
                int iy1 = (int)ceil((by1 - min_y) * inv_dy);
                if (ix1 >= 0 && ix0 < tw && iy1 >= 0 && iy0 < th) {
                    if (ix0 < 0) ix0 = 0; if (ix1 >= tw) ix1 = tw - 1;
                    if (iy0 < 0) iy0 = 0; if (iy1 >= th) iy1 = th - 1;
                    for (int iy = iy0; iy <= iy1; iy++) {
                        float wy = (float)(min_y + ((double)iy + 0.5) / inv_dy);
                        uint8_t *row = mask + (size_t)iy * (size_t)tw;
                        for (int ix = ix0; ix <= ix1; ix++) {
                            float wx = (float)(min_x + ((double)ix + 0.5) / inv_dx);
                            float d = sdf_segment(wx, wy, (float)px, (float)py, (float)qx, (float)qy) - hr;
                            float cov = f32_clamp(0.5f - d * inv_px_mm, 0.0f, 1.0f);
                            if (cov > 0.0f) mask_blend_px(row, ix, cov, is_dark);
                        }
                    }
                }
                px = qx; py = qy;
            }
        } else if (op->kind == OP_CIRCLE) {
            float cx = (float)op->d0, cy = (float)op->d1, r = 0.5f * (float)op->d2;
            float hw = (float)op->d3, hh = (float)op->d4, rot = (float)op->d5;
            if (r <= 1e-6f) continue;
            int ix0 = (int)floor((cx - r - px_mm - min_x) * inv_dx);
            int ix1 = (int)ceil((cx + r + px_mm - min_x) * inv_dx);
            int iy0 = (int)floor((cy - r - px_mm - min_y) * inv_dy);
            int iy1 = (int)ceil((cy + r + px_mm - min_y) * inv_dy);
            if (ix1 < 0 || ix0 >= tw || iy1 < 0 || iy0 >= th) continue;
            if (ix0 < 0) ix0 = 0; if (ix1 >= tw) ix1 = tw - 1;
            if (iy0 < 0) iy0 = 0; if (iy1 >= th) iy1 = th - 1;
            float co = 1.0f, si = 0.0f;
            if (hh > 1e-6f && fabsf(rot) > 1e-6f) {
                float rd = (float)(-rot * GF_DEG2RAD); co = cosf(rd); si = sinf(rd);
            }
            for (int iy = iy0; iy <= iy1; iy++) {
                float dy = (float)(min_y + ((double)iy + 0.5) / inv_dy) - cy;
                uint8_t *row = mask + (size_t)iy * (size_t)tw;
                for (int ix = ix0; ix <= ix1; ix++) {
                    float dx = (float)(min_x + ((double)ix + 0.5) / inv_dx) - cx;
                    float d = sqrtf(dx * dx + dy * dy) - r;
                    if (hw > 1e-6f) {
                        float lx = dx * co - dy * si, ly = dx * si + dy * co;
                        float hd = -sdf_hole_local(lx, ly, hw, hh);
                        if (hd > d) d = hd;
                    }
                    float cov = f32_clamp(0.5f - d * inv_px_mm, 0.0f, 1.0f);
                    if (cov > 0.0f) mask_blend_px(row, ix, cov, is_dark);
                }
            }
        } else if (op->kind == OP_RECT || op->kind == OP_OBROUND) {
            float cx = (float)op->d0, cy = (float)op->d1;
            float rw = (float)op->d2, rh = (float)op->d3;
            float hw = (float)op->d4, hh = (float)op->d5, rot = (float)op->d6;
            if (rw <= 1e-6f || rh <= 1e-6f) continue;
            float hbw = 0.5f * rw, hbh = 0.5f * rh;
            float co = 1.0f, si = 0.0f;
            float ex = hbw, ey = hbh;
            if (fabsf(rot) > 1e-6f) {
                float rd = (float)(-rot * GF_DEG2RAD); co = cosf(rd); si = sinf(rd);
                ex = hbw * fabsf(co) + hbh * fabsf(si);
                ey = hbw * fabsf(si) + hbh * fabsf(co);
            }
            int ix0 = (int)floor((cx - ex - px_mm - min_x) * inv_dx);
            int ix1 = (int)ceil((cx + ex + px_mm - min_x) * inv_dx);
            int iy0 = (int)floor((cy - ey - px_mm - min_y) * inv_dy);
            int iy1 = (int)ceil((cy + ey + px_mm - min_y) * inv_dy);
            if (ix1 < 0 || ix0 >= tw || iy1 < 0 || iy0 >= th) continue;
            if (ix0 < 0) ix0 = 0; if (ix1 >= tw) ix1 = tw - 1;
            if (iy0 < 0) iy0 = 0; if (iy1 >= th) iy1 = th - 1;
            int is_obr = (op->kind == OP_OBROUND);
            float obr_r = 0.5f * (rw < rh ? rw : rh);
            float obr_sp = 0.5f * fabsf(rw - rh);
            for (int iy = iy0; iy <= iy1; iy++) {
                float dy = (float)(min_y + ((double)iy + 0.5) / inv_dy) - cy;
                uint8_t *row = mask + (size_t)iy * (size_t)tw;
                for (int ix = ix0; ix <= ix1; ix++) {
                    float dx = (float)(min_x + ((double)ix + 0.5) / inv_dx) - cx;
                    float lx = dx * co - dy * si;
                    float ly = dx * si + dy * co;
                    float d;
                    if (!is_obr) {
                        d = sdf_box(lx, ly, hbw, hbh);
                    } else if (rw >= rh) {
                        float clx = f32_clamp(lx, -obr_sp, obr_sp);
                        d = sqrtf((lx - clx) * (lx - clx) + ly * ly) - obr_r;
                    } else {
                        float cly = f32_clamp(ly, -obr_sp, obr_sp);
                        d = sqrtf(lx * lx + (ly - cly) * (ly - cly)) - obr_r;
                    }
                    if (hw > 1e-6f) {
                        float hd = -sdf_hole_local(lx, ly, hw, hh);
                        if (hd > d) d = hd;
                    }
                    float cov = f32_clamp(0.5f - d * inv_px_mm, 0.0f, 1.0f);
                    if (cov > 0.0f) mask_blend_px(row, ix, cov, is_dark);
                }
            }
        } else if (op->kind == OP_POLY) {
            uint32_t nv = op->count;
            if (nv < 3 || op->d2 <= 1e-6) continue;
            Pt2D *pts = (Pt2D *)malloc((size_t)nv * sizeof(Pt2D));
            double r = 0.5 * op->d2, base = op->d3 * GF_DEG2RAD, step = GF_TWO_PI / (double)nv;
            for (uint32_t k = 0; k < nv; k++) {
                double ang = base + k * step;
                pts[k].x = op->d0 + r * cos(ang);
                pts[k].y = op->d1 + r * sin(ang);
            }
            rast_polygon_pts(mask, tw, th, min_x, min_y, inv_dx, inv_dy, pts, nv, is_dark,
                             op->d4 > 1e-6, op->d0, op->d1, op->d4, op->d5, op->d3);
            free(pts);
        } else if (op->kind == OP_POLYGON) {
            if (op->count < 3) continue;
            rast_polygon_pts(mask, tw, th, min_x, min_y, inv_dx, inv_dy, L->pts + op->idx, op->count,
                             is_dark, op->d2 > 1e-6, op->d0, op->d1, op->d2, op->d3, op->d4);
        } else if (op->kind == OP_REGION) {
            const ContourSpan *cs = L->contours + op->idx;
            for (uint32_t ci = 0; ci < op->count; ci++) {
                uint32_t sc = cs[ci].seg_count;
                if (sc == 0) continue;
                if (cs[ci].is_poly) {
                    rast_polygon_pts(mask, tw, th, min_x, min_y, inv_dx, inv_dy,
                                     L->pts + cs[ci].seg_start, sc, is_dark, 0, 0, 0, 0, 0, 0);
                } else {
                    /* Flatten arc contour into polyline */
                    const ContourSeg *segs = L->segs + cs[ci].seg_start;
                    uint32_t cap = sc * 12 + 16, plen = 0;
                    Pt2D *poly = (Pt2D *)malloc((size_t)cap * sizeof(Pt2D));
                    for (uint32_t si = 0; si < sc; si++) {
                        const ContourSeg *sg = &segs[si];
                        if (plen + 64 >= cap) {
                            cap *= 2;
                            poly = (Pt2D *)realloc(poly, (size_t)cap * sizeof(Pt2D));
                        }
                        if (!sg->is_arc) {
                            if (plen == 0) poly[plen++] = (Pt2D){sg->x1, sg->y1};
                            poly[plen++] = (Pt2D){sg->x2, sg->y2};
                        } else {
                            int cw = (sg->flags & ARC_CW) != 0, full = (sg->flags & ARC_FULL) != 0;
                            double a1 = atan2(sg->y1 - sg->cy, sg->x1 - sg->cx);
                            double sw = arc_sweep_c(sg->x1, sg->y1, sg->x2, sg->y2, sg->cx, sg->cy, cw, full);
                            int steps = (int)ceil(sw / (M_PI / 16.0));
                            if (steps < 4) steps = 4;
                            if (steps > 64) steps = 64;
                            if (plen == 0) poly[plen++] = (Pt2D){sg->x1, sg->y1};
                            for (int k = 1; k <= steps; k++) {
                                double ang = cw ? (a1 - sw * k / steps) : (a1 + sw * k / steps);
                                poly[plen++] = (Pt2D){sg->cx + sg->r * cos(ang), sg->cy + sg->r * sin(ang)};
                            }
                        }
                    }
                    if (plen >= 3) {
                        rast_polygon_pts(mask, tw, th, min_x, min_y, inv_dx, inv_dy, poly, plen, is_dark, 0, 0, 0, 0, 0, 0);
                    }
                    free(poly);
                }
            }
        } else if (op->kind == OP_MACRO_MASKED) {
            if (op->idx >= L->mmacros_len) continue;
            const MaskedMacroEntry *me = &L->mmacros[op->idx];
            if (!me->has_bbox) continue;
            double mw = me->max_x - me->min_x, mh = me->max_y - me->min_y;
            if (mw <= 1e-6 || mh <= 1e-6) continue;
            int ltw = (int)ceil(mw * inv_dx * 1.5) + 4;
            int lth = (int)ceil(mh * inv_dy * 1.5) + 4;
            if (ltw < 8) ltw = 8; if (ltw > 512) ltw = 512;
            if (lth < 8) lth = 8; if (lth > 512) lth = 512;
            double pad = 2.0 * px_mm;
            double lx0 = me->min_x - pad, ly0 = me->min_y - pad;
            double lmw = mw + 2.0 * pad, lmh = mh + 2.0 * pad;
            uint8_t *lm = (uint8_t *)calloc((size_t)ltw * (size_t)lth, 1);
            rast_ops_into_mask(L, L->mops + me->op_start, me->op_count, lm, ltw, lth, lx0, ly0, lmw, lmh, 0);
            /* Forward bbox of transformed macro */
            double a = op->d2, b = op->d3, c = op->d4, d = op->d5, fx = op->d0, fy = op->d1;
            double det = a * d - b * c;
            if (fabs(det) > 1e-12) {
                double ia = d / det, ib = -b / det, ic = -c / det, id = a / det;
                double xs[4] = {lx0, lx0 + lmw, lx0 + lmw, lx0};
                double ys[4] = {ly0, ly0, ly0 + lmh, ly0 + lmh};
                double wx0 = 1e30, wy0 = 1e30, wx1 = -1e30, wy1 = -1e30;
                for (int k = 0; k < 4; k++) {
                    double tx = a * xs[k] + b * ys[k] + fx;
                    double ty = c * xs[k] + d * ys[k] + fy;
                    if (tx < wx0) wx0 = tx; if (tx > wx1) wx1 = tx;
                    if (ty < wy0) wy0 = ty; if (ty > wy1) wy1 = ty;
                }
                int ix0 = (int)floor((wx0 - min_x) * inv_dx);
                int ix1 = (int)ceil((wx1 - min_x) * inv_dx);
                int iy0 = (int)floor((wy0 - min_y) * inv_dy);
                int iy1 = (int)ceil((wy1 - min_y) * inv_dy);
                if (ix0 < 0) ix0 = 0; if (ix1 >= tw) ix1 = tw - 1;
                if (iy0 < 0) iy0 = 0; if (iy1 >= th) iy1 = th - 1;
                for (int iy = iy0; iy <= iy1; iy++) {
                    double wy = min_y + ((double)iy + 0.5) / inv_dy - fy;
                    uint8_t *row = mask + (size_t)iy * (size_t)tw;
                    for (int ix = ix0; ix <= ix1; ix++) {
                        double wx = min_x + ((double)ix + 0.5) / inv_dx - fx;
                        double ux = ia * wx + ib * wy;
                        double uy = ic * wx + id * wy;
                        int mx_i = (int)((ux - lx0) * (double)ltw / lmw);
                        int my_i = (int)((uy - ly0) * (double)lth / lmh);
                        if (mx_i >= 0 && mx_i < ltw && my_i >= 0 && my_i < lth) {
                            uint8_t mv = lm[(size_t)my_i * (size_t)ltw + (size_t)mx_i];
                            if (mv > 0) mask_blend_px(row, ix, (float)mv / 255.0f, is_dark);
                        }
                    }
                }
            }
            free(lm);
        }
    }
}

static void rasterize_layer_mask_c(
    const FastLayer *L,
    double min_x, double min_y, double max_x, double max_y,
    int tw, int th,
    uint8_t *out_mask
) {
    size_t npix = (size_t)tw * (size_t)th;
    if (!L || (L->ops_len == 0 && L->image_polarity == 1)) {
        memset(out_mask, 0, npix);
        return;
    }
    int inv = (L->image_polarity == 0);
    memset(out_mask, inv ? 255 : 0, npix);
    double w_mm = max_x - min_x, h_mm = max_y - min_y;
    if (w_mm <= 1e-9 || h_mm <= 1e-9) return;
    rast_ops_into_mask(L, L->ops, L->ops_len, out_mask, tw, th, min_x, min_y, w_mm, h_mm, inv);
}

/* ============================================================================
 * PART 2: PHYSICALLY-BASED PCB SURFACE TEXTURE BAKER (WITH CONTACT AO SHADOWS)
 * ============================================================================ */

typedef struct {
    float cx, cy, hx, hy, co, si, h;
} ShadowBox;

typedef struct {
    float mask_r, mask_g, mask_b;
    float cop_mask_r, cop_mask_g, cop_mask_b;
    float pad_r, pad_g, pad_b, pad_metal, pad_rough;
    float silk_r, silk_g, silk_b;
    float fr4_r, fr4_g, fr4_b;
    float min_x, min_y, w_mm, h_mm;
} PcbThemeParams;

static void bake_pcb_surface_c(
    int tw, int th,
    const uint8_t *m_cop,
    const uint8_t *m_mask,
    const uint8_t *m_silk,
    const uint8_t *m_drill,
    const uint8_t *m_board,
    const PcbThemeParams *tp,
    const ShadowBox *shadows, int nshadows,
    uint8_t *out_albedo, /* tw * th * 4 (RGBA linear-ish) */
    uint8_t *out_mrh     /* tw * th * 4 (metallic, roughness, height, alpha_cutout) */
) {
    float dx_mm = tp->w_mm / (float)tw;
    float dy_mm = tp->h_mm / (float)th;

    for (int iy = 0; iy < th; iy++) {
        float wy = tp->min_y + ((float)iy + 0.5f) * dy_mm;
        /* Subtle fiberglass weave frequency (~0.35 mm pitch) */
        float weave_y = sinf(wy * 18.0f);
        size_t row_off = (size_t)iy * (size_t)tw;
        for (int ix = 0; ix < tw; ix++) {
            size_t idx = row_off + (size_t)ix;
            size_t p4 = idx * 4;

            uint8_t bd = m_board ? m_board[idx] : 255;
            uint8_t dr = m_drill ? m_drill[idx] : 0;
            uint8_t hole_a = (uint8_t)(((uint32_t)bd * (255u - (uint32_t)dr) + 127u) / 255u);

            float wx = tp->min_x + ((float)ix + 0.5f) * dx_mm;
            float weave = 1.0f + 0.028f * (sinf(wx * 18.0f) * weave_y);

            float f_cop = m_cop ? (float)m_cop[idx] * (1.0f / 255.0f) : 0.0f;
            float f_msk = m_mask ? (float)m_mask[idx] * (1.0f / 255.0f) : 0.0f;
            float f_slk = m_silk ? (float)m_silk[idx] * (1.0f / 255.0f) : 0.0f;

            /* 1. Solder mask over FR4 vs solder mask over copper traces */
            float r = f32_lerp(tp->mask_r * weave, tp->cop_mask_r, f_cop);
            float g = f32_lerp(tp->mask_g * weave, tp->cop_mask_g, f_cop);
            float b = f32_lerp(tp->mask_b * weave, tp->cop_mask_b, f_cop);
            float met = 0.0f;
            float rgh = f32_lerp(0.36f, 0.23f, f_cop);
            float hgt = f32_lerp(0.18f, 0.62f, f_cop);

            /* 2. Exposed solder mask opening: shiny metal pad (if copper) or bare FR4 */
            if (f_msk > 0.004f) {
                float open_r = f32_lerp(tp->fr4_r * weave, tp->pad_r, f_cop);
                float open_g = f32_lerp(tp->fr4_g * weave, tp->pad_g, f_cop);
                float open_b = f32_lerp(tp->fr4_b * weave, tp->pad_b, f_cop);
                float open_met = f32_lerp(0.0f, tp->pad_metal, f_cop);
                float open_rgh = f32_lerp(0.62f, tp->pad_rough, f_cop);
                float open_hgt = f32_lerp(0.05f, 0.78f, f_cop);
                r = f32_lerp(r, open_r, f_msk);
                g = f32_lerp(g, open_g, f_msk);
                b = f32_lerp(b, open_b, f_msk);
                met = f32_lerp(met, open_met, f_msk);
                rgh = f32_lerp(rgh, open_rgh, f_msk);
                hgt = f32_lerp(hgt, open_hgt, f_msk);
            }

            /* 3. Silkscreen clipped outside solder mask openings */
            float eff_silk = f_slk * (1.0f - f_msk * 0.92f);
            if (eff_silk > 0.004f) {
                r = f32_lerp(r, tp->silk_r, eff_silk);
                g = f32_lerp(g, tp->silk_g, eff_silk);
                b = f32_lerp(b, tp->silk_b, eff_silk);
                met = f32_lerp(met, 0.0f, eff_silk);
                rgh = f32_lerp(rgh, 0.74f, eff_silk);
                hgt = f32_lerp(hgt, 0.92f, eff_silk);
            }

            /* 4. Soft Ambient Occlusion contact shadows cast by components resting on PCB */
            if (nshadows > 0) {
                float ao = 1.0f;
                for (int s = 0; s < nshadows; s++) {
                    const ShadowBox *sb = &shadows[s];
                    float rx = wx - sb->cx, ry = wy - sb->cy;
                    float spread = 0.55f + 0.22f * fminf(sb->h, 6.0f);
                    if (fabsf(rx) > sb->hx + sb->hy + spread || fabsf(ry) > sb->hx + sb->hy + spread) continue;
                    /* Slight directional offset toward key light shadow (-X, -Y) */
                    float lx = rx * sb->co + ry * sb->si;
                    float ly = -rx * sb->si + ry * sb->co;
                    float d = sdf_box(lx, ly, sb->hx, sb->hy);
                    if (d < spread) {
                        float t = f32_clamp(1.0f - (d + 0.15f) / (spread + 0.15f), 0.0f, 1.0f);
                        float occ = 1.0f - 0.58f * t * t;
                        if (occ < ao) ao = occ;
                    }
                }
                r *= ao; g *= ao; b *= ao;
            }

            out_albedo[p4 + 0] = f32_to_u8(r);
            out_albedo[p4 + 1] = f32_to_u8(g);
            out_albedo[p4 + 2] = f32_to_u8(b);
            out_albedo[p4 + 3] = 255;

            out_mrh[p4 + 0] = f32_to_u8(met);
            out_mrh[p4 + 1] = f32_to_u8(rgh);
            out_mrh[p4 + 2] = f32_to_u8(hgt);
            out_mrh[p4 + 3] = hole_a;
        }
    }
}

/* ============================================================================
 * PART 3: COOK-TORRANCE GGX PBR 3D SOFTWARE RASTERIZER (2x2 SSAA, BAND-PARALLEL)
 * ============================================================================ */

typedef struct {
    float x, y, z;
} Vec3;

static inline Vec3 v3_add(Vec3 a, Vec3 b) { return (Vec3){a.x + b.x, a.y + b.y, a.z + b.z}; }
static inline Vec3 v3_sub(Vec3 a, Vec3 b) { return (Vec3){a.x - b.x, a.y - b.y, a.z - b.z}; }
static inline Vec3 v3_mul(Vec3 a, float s) { return (Vec3){a.x * s, a.y * s, a.z * s}; }
static inline float v3_dot(Vec3 a, Vec3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
static inline Vec3 v3_cross(Vec3 a, Vec3 b) {
    return (Vec3){a.y * b.z - a.z * b.y, a.z * b.x - a.x * b.z, a.x * b.y - a.y * b.x};
}
static inline Vec3 v3_norm(Vec3 a) {
    float l = sqrtf(a.x * a.x + a.y * a.y + a.z * a.z);
    if (l <= 1e-12f) return (Vec3){0.0f, 0.0f, 1.0f};
    float inv = 1.0f / l;
    return (Vec3){a.x * inv, a.y * inv, a.z * inv};
}

typedef struct {
    float r, g, b, a, metallic, roughness;
} FastMat3D;

typedef struct {
    Vec3 eye, right, up, fwd;
    float focal; /* in super-sampled pixels */
    float cx, cy;
} FastCam3D;

typedef struct {
    float min_x, min_y, max_x, max_y;
    float thickness;
    int tw, th;
    float floor_z;
    int draw_floor_shadow;
} FastBoard3D;

typedef struct {
    float bg_top_r, bg_top_g, bg_top_b;
    float bg_bot_r, bg_bot_g, bg_bot_b;
    int transparent_bg;
} FastBg3D;

/* Procedural studio softbox + hemisphere environment reflection */
static inline Vec3 sample_studio_env(Vec3 R, float rough) {
    /* Soft overhead studio key softbox & horizon sweep */
    float up_t = f32_clamp(R.z * 0.5f + 0.5f, 0.0f, 1.0f);
    Vec3 sky = {0.82f, 0.87f, 0.96f};
    Vec3 gnd = {0.14f, 0.15f, 0.17f};
    Vec3 env = {
        f32_lerp(gnd.x, sky.x, up_t),
        f32_lerp(gnd.y, sky.y, up_t),
        f32_lerp(gnd.z, sky.z, up_t)
    };
    /* Crisp overhead studio softbox strip reflections (gives metals authentic gleam!) */
    float sharp = f32_lerp(28.0f, 2.5f, rough);
    Vec3 box1 = v3_norm((Vec3){-0.45f, -0.35f, 0.82f});
    Vec3 box2 = v3_norm((Vec3){0.55f, 0.40f, 0.72f});
    float s1 = powf(fmaxf(0.0f, v3_dot(R, box1)), sharp);
    float s2 = powf(fmaxf(0.0f, v3_dot(R, box2)), sharp * 0.7f);
    float gain = f32_lerp(1.45f, 0.25f, rough);
    env.x += gain * (s1 * 1.10f + s2 * 0.55f);
    env.y += gain * (s1 * 1.06f + s2 * 0.62f);
    env.z += gain * (s1 * 0.98f + s2 * 0.75f);
    return env;
}

/* Cook-Torrance GGX PBR shader with 3-point studio lighting & ACES filmic tone mapping */
static inline void shade_pbr(
    Vec3 N, Vec3 V,
    float ar, float ag, float ab,
    float metallic, float roughness,
    float *out_r, float *out_g, float *out_b
) {
    float rgh = f32_clamp(roughness, 0.06f, 0.98f);
    float alpha = rgh * rgh;
    float a2 = alpha * alpha;
    float ndotv = fmaxf(v3_dot(N, V), 0.001f);

    float f0r = f32_lerp(0.04f, ar, metallic);
    float f0g = f32_lerp(0.04f, ag, metallic);
    float f0b = f32_lerp(0.04f, ab, metallic);
    float diff_scale = (1.0f - metallic) * (1.0f / (float)M_PI);

    /* 3-point studio light directions (world +Z up) — angled to avoid flat-board specular washout */
    static const float ldirs[3][3] = {
        {-0.56f,  0.24f,  0.79f}, /* Key light: warm studio top-left-back */
        { 0.68f, -0.35f,  0.64f}, /* Fill light: cool studio top-right-front */
        { 0.15f,  0.82f,  0.55f}  /* Rim light: crisp edge kicker */
    };
    static const float lcols[3][3] = {
        {2.55f, 2.46f, 2.30f},
        {0.85f, 0.94f, 1.12f},
        {1.05f, 1.10f, 1.18f}
    };

    float lo_r = 0.0f, lo_g = 0.0f, lo_b = 0.0f;
    float k_g = (rgh + 1.0f) * (rgh + 1.0f) * 0.125f;
    float gv = ndotv / (ndotv * (1.0f - k_g) + k_g);

    for (int li = 0; li < 3; li++) {
        Vec3 L = {ldirs[li][0], ldirs[li][1], ldirs[li][2]};
        float ndotl = v3_dot(N, L);
        if (ndotl <= 0.0001f) continue;

        Vec3 H = v3_norm(v3_add(V, L));
        float ndoth = fmaxf(v3_dot(N, H), 0.0f);
        float hdotv = fmaxf(v3_dot(H, V), 0.0f);

        /* GGX D */
        float denom = ndoth * ndoth * (a2 - 1.0f) + 1.0f;
        float D = a2 / ((float)M_PI * denom * denom + 1e-6f);
        /* Schlick-GGX G */
        float gl = ndotl / (ndotl * (1.0f - k_g) + k_g);
        float G = gv * gl;
        /* Fresnel-Schlick F */
        float om = 1.0f - hdotv;
        float om5 = om * om * om * om * om;
        float fr = f0r + (1.0f - f0r) * om5;
        float fg = f0g + (1.0f - f0g) * om5;
        float fb = f0b + (1.0f - f0b) * om5;

        float spec_fac = (D * G) / (4.0f * ndotv * ndotl + 1e-5f);
        float dr = (1.0f - fr) * diff_scale * ar;
        float dg = (1.0f - fg) * diff_scale * ag;
        float db = (1.0f - fb) * diff_scale * ab;

        lo_r += (dr + fr * spec_fac) * lcols[li][0] * ndotl;
        lo_g += (dg + fg * spec_fac) * lcols[li][1] * ndotl;
        lo_b += (db + fb * spec_fac) * lcols[li][2] * ndotl;
    }

    /* Ambient hemisphere diffuse + environment specular reflection (rich dielectrics, gleaming metals, no flat-board glare) */
    float hemi = f32_clamp(N.z * 0.5f + 0.5f, 0.0f, 1.0f);
    float amb_r = f32_lerp(0.08f, 0.24f, hemi);
    float amb_g = f32_lerp(0.09f, 0.25f, hemi);
    float amb_b = f32_lerp(0.11f, 0.28f, hemi);

    Vec3 R = v3_sub(v3_mul(N, 2.0f * v3_dot(N, V)), V);
    Vec3 env = sample_studio_env(R, f32_lerp(fmaxf(rgh, 0.55f), rgh, metallic));
    float omv = 1.0f - ndotv;
    float omv5 = omv * omv * omv * omv * omv;
    float env_w = f32_lerp(0.18f, 0.94f, metallic) * f32_lerp(1.0f, 0.35f, rgh);
    float efr = (f0r + (fmaxf(1.0f - rgh, f0r) - f0r) * omv5 * 0.30f) * env_w;
    float efg = (f0g + (fmaxf(1.0f - rgh, f0g) - f0g) * omv5 * 0.30f) * env_w;
    float efb = (f0b + (fmaxf(1.0f - rgh, f0b) - f0b) * omv5 * 0.30f) * env_w;

    float cr = lo_r + (1.0f - metallic) * ar * amb_r + efr * env.x;
    float cg = lo_g + (1.0f - metallic) * ag * amb_g + efg * env.y;
    float cb = lo_b + (1.0f - metallic) * ab * amb_b + efb * env.z;

    /* ACES Filmic Tone Mapping */
    cr = (cr * (2.51f * cr + 0.03f)) / (cr * (2.43f * cr + 0.59f) + 0.14f);
    cg = (cg * (2.51f * cg + 0.03f)) / (cg * (2.43f * cg + 0.59f) + 0.14f);
    cb = (cb * (2.51f * cb + 0.03f)) / (cb * (2.43f * cb + 0.59f) + 0.14f);

    /* Gamma 2.2 encoding */
    *out_r = powf(f32_clamp(cr, 0.0f, 1.0f), 1.0f / 2.2f);
    *out_g = powf(f32_clamp(cg, 0.0f, 1.0f), 1.0f / 2.2f);
    *out_b = powf(f32_clamp(cb, 0.0f, 1.0f), 1.0f / 2.2f);
}

static inline int project_pt(const FastCam3D *cam, Vec3 p, float *sx, float *sy, float *depth) {
    Vec3 d = v3_sub(p, cam->eye);
    float z = v3_dot(d, cam->fwd);
    if (z <= 0.05f) return 0;
    float x = v3_dot(d, cam->right);
    float y = v3_dot(d, cam->up);
    float invz = cam->focal / z;
    *sx = cam->cx + x * invz;
    *sy = cam->cy - y * invz;
    *depth = z;
    return 1;
}

/* Bilinear sample helper on 4-byte-per-pixel texture */
static inline void sample_tex4(const uint8_t *tex, int tw, int th, float u, float v, float out[4]) {
    float fx = f32_clamp(u, 0.0f, 1.0f) * (float)(tw - 1);
    float fy = f32_clamp(v, 0.0f, 1.0f) * (float)(th - 1);
    int x0 = (int)fx, y0 = (int)fy;
    int x1 = x0 + 1 < tw ? x0 + 1 : tw - 1;
    int y1 = y0 + 1 < th ? y0 + 1 : th - 1;
    float tx = fx - (float)x0, ty = fy - (float)y0;
    const uint8_t *p00 = tex + ((size_t)y0 * (size_t)tw + (size_t)x0) * 4;
    const uint8_t *p10 = tex + ((size_t)y0 * (size_t)tw + (size_t)x1) * 4;
    const uint8_t *p01 = tex + ((size_t)y1 * (size_t)tw + (size_t)x0) * 4;
    const uint8_t *p11 = tex + ((size_t)y1 * (size_t)tw + (size_t)x1) * 4;
    float w00 = (1.0f - tx) * (1.0f - ty);
    float w10 = tx * (1.0f - ty);
    float w01 = (1.0f - tx) * ty;
    float w11 = tx * ty;
    const float inv255 = 1.0f / 255.0f;
    for (int c = 0; c < 4; c++) {
        out[c] = (p00[c] * w00 + p10[c] * w10 + p01[c] * w01 + p11[c] * w11) * inv255;
    }
}

/* Render a horizontal output band [out_y0, out_y1) with 2x2 SSAA */
static void render_scene_3d_band_c(
    int out_w, int out_h, int out_y0, int out_y1,
    const FastCam3D *cam,
    const FastBoard3D *brd,
    const uint8_t *top_alb, const uint8_t *top_mrh,
    const uint8_t *bot_alb, const uint8_t *bot_mrh,
    const float *verts, const float *norms,
    const int32_t *tris, uint32_t ntris,
    const int32_t *tri_mats, const FastMat3D *mats, uint32_t nmats,
    const FastBg3D *bg,
    uint8_t *out_rgba /* (out_y1 - out_y0) * out_w * 4 */
) {
    int sw = out_w * 2;
    int sy0 = out_y0 * 2;
    int sy1 = out_y1 * 2;
    int sh_band = sy1 - sy0;
    size_t npix = (size_t)sw * (size_t)sh_band;

    float *zbuf = (float *)malloc(npix * sizeof(float));
    float *cbuf = (float *)malloc(npix * 4 * sizeof(float));

    float b_cx = 0.5f * (brd->min_x + brd->max_x);
    float b_cy = 0.5f * (brd->min_y + brd->max_y);
    float b_hx = 0.5f * (brd->max_x - brd->min_x);
    float b_hy = 0.5f * (brd->max_y - brd->min_y);
    float inv_bw = 1.0f / fmaxf(1e-6f, brd->max_x - brd->min_x);
    float inv_bh = 1.0f / fmaxf(1e-6f, brd->max_y - brd->min_y);
    float b_diag = sqrtf(b_hx * b_hx + b_hy * b_hy);

    /* 1. Initialize studio backdrop + soft studio floor shadow + analytic PCB top/bottom planes */
    for (int ly = 0; ly < sh_band; ly++) {
        int sy = sy0 + ly;
        float v_screen = (float)sy / (float)(out_h * 2);
        float bg_r = f32_lerp(bg->bg_top_r, bg->bg_bot_r, v_screen);
        float bg_g = f32_lerp(bg->bg_top_g, bg->bg_bot_g, v_screen);
        float bg_b = f32_lerp(bg->bg_top_b, bg->bg_bot_b, v_screen);
        float bg_a = bg->transparent_bg ? 0.0f : 1.0f;

        float dy_cam = (cam->cy - ((float)sy + 0.5f)) / cam->focal;
        Vec3 ray_y = v3_add(cam->fwd, v3_mul(cam->up, dy_cam));

        size_t row = (size_t)ly * (size_t)sw;
        for (int sx = 0; sx < sw; sx++) {
            size_t idx = row + (size_t)sx;
            float dx_cam = (((float)sx + 0.5f) - cam->cx) / cam->focal;
            Vec3 ray = v3_norm(v3_add(ray_y, v3_mul(cam->right, dx_cam)));

            float pr = bg_r, pg = bg_g, pb = bg_b, pa = bg_a;
            float best_z = 1e30f;

            /* Subtle radial studio vignette + floor drop shadow */
            if (!bg->transparent_bg) {
                float vx = ((float)sx / (float)sw - 0.5f) * 1.35f;
                float vy = (v_screen - 0.48f) * 1.35f;
                float vig = f32_clamp(1.0f - 0.16f * (vx * vx + vy * vy), 0.78f, 1.0f);
                pr *= vig; pg *= vig; pb *= vig;

                if (brd->draw_floor_shadow && ray.z < -1e-4f) {
                    float tf = (brd->floor_z - cam->eye.z) / ray.z;
                    if (tf > 0.0f) {
                        float fx = cam->eye.x + ray.x * tf;
                        float fy = cam->eye.y + ray.y * tf;
                        /* Offset shadow gently away from key light */
                        float sd = sdf_box(fx - (b_cx + 0.04f * b_diag), fy - (b_cy + 0.04f * b_diag), b_hx * 1.02f, b_hy * 1.02f);
                        float blur = fmaxf(3.0f, 0.14f * b_diag);
                        if (sd < blur) {
                            float st = f32_clamp(1.0f - (sd + blur * 0.25f) / (blur * 1.25f), 0.0f, 1.0f);
                            float sh = 1.0f - 0.24f * st * st;
                            pr *= sh; pg *= sh; pb *= sh;
                        }
                    }
                }
            }

            /* Exact ray-plane intersection against Top (z=thickness) and Bottom (z=0) PCB planes!
             * Gives razor-sharp perspective-correct texturing, bump-mapped copper traces, & crisp drilled holes! */
            if (fabsf(ray.z) > 1e-6f) {
                for (int face = 0; face < 2; face++) {
                    const uint8_t *alb = (face == 0) ? top_alb : bot_alb;
                    const uint8_t *mrh = (face == 0) ? top_mrh : bot_mrh;
                    if (!alb || !mrh) continue;
                    float z_plane = (face == 0) ? brd->thickness : 0.0f;
                    float n_z = (face == 0) ? 1.0f : -1.0f;
                    /* Back-face cull */
                    if (ray.z * n_z > 0.0f) continue;
                    float t = (z_plane - cam->eye.z) / ray.z;
                    if (t <= 0.05f) continue;
                    /* Depth along camera forward axis (matches vertex zbuf!) */
                    float depth = t * v3_dot(ray, cam->fwd);
                    if (depth >= best_z) continue;

                    float wx = cam->eye.x + ray.x * t;
                    float wy = cam->eye.y + ray.y * t;
                    if (wx < brd->min_x || wx > brd->max_x || wy < brd->min_y || wy > brd->max_y) continue;

                    float u = (wx - brd->min_x) * inv_bw;
                    float v = (wy - brd->min_y) * inv_bh;
                    float sm[4];
                    sample_tex4(mrh, brd->tw, brd->th, u, v, sm);
                    if (sm[3] < 0.45f) continue; /* Cut-out drilled hole or outside outline! */

                    float sa[4];
                    sample_tex4(alb, brd->tw, brd->th, u, v, sa);

                    /* Finite-difference normal bump map from copper/pad/silk height channel sm[2] */
                    float du = 1.0f / (float)brd->tw;
                    float dv = 1.0f / (float)brd->th;
                    float hx_r[4], hx_l[4], hy_u[4], hy_d[4];
                    sample_tex4(mrh, brd->tw, brd->th, u + du, v, hx_r);
                    sample_tex4(mrh, brd->tw, brd->th, u - du, v, hx_l);
                    sample_tex4(mrh, brd->tw, brd->th, u, v + dv, hy_u);
                    sample_tex4(mrh, brd->tw, brd->th, u, v - dv, hy_d);
                    float bump_str = 0.55f;
                    float dhd_x = (hx_r[2] - hx_l[2]) * bump_str;
                    float dhd_y = (hy_u[2] - hy_d[2]) * bump_str;
                    Vec3 N = v3_norm((Vec3){-dhd_x, -dhd_y, n_z});
                    Vec3 V = v3_mul(ray, -1.0f);

                    float sr, sg, sb;
                    shade_pbr(N, V, sa[0], sa[1], sa[2], sm[0], sm[1], &sr, &sg, &sb);
                    best_z = depth;
                    pr = sr; pg = sg; pb = sb; pa = 1.0f;
                }
            }

            zbuf[idx] = best_z;
            cbuf[idx * 4 + 0] = pr;
            cbuf[idx * 4 + 1] = pg;
            cbuf[idx * 4 + 2] = pb;
            cbuf[idx * 4 + 3] = pa;
        }
    }

    /* 2. Rasterize all 3D triangles (FR-4 edges, plated drill barrels, all 3D components) */
    for (uint32_t ti = 0; ti < ntris; ti++) {
        int32_t i0 = tris[ti * 3 + 0];
        int32_t i1 = tris[ti * 3 + 1];
        int32_t i2 = tris[ti * 3 + 2];
        Vec3 p0 = {verts[i0 * 3 + 0], verts[i0 * 3 + 1], verts[i0 * 3 + 2]};
        Vec3 p1 = {verts[i1 * 3 + 0], verts[i1 * 3 + 1], verts[i1 * 3 + 2]};
        Vec3 p2 = {verts[i2 * 3 + 0], verts[i2 * 3 + 1], verts[i2 * 3 + 2]};

        float sx0, sy0_p, z0, sx1, sy1_p, z1, sx2, sy2_p, z2;
        if (!project_pt(cam, p0, &sx0, &sy0_p, &z0)) continue;
        if (!project_pt(cam, p1, &sx1, &sy1_p, &z1)) continue;
        if (!project_pt(cam, p2, &sx2, &sy2_p, &z2)) continue;

        /* Screen-space bounding box & band rejection */
        float min_sy_f = fminf(sy0_p, fminf(sy1_p, sy2_p));
        float max_sy_f = fmaxf(sy0_p, fmaxf(sy1_p, sy2_p));
        if (max_sy_f < (float)sy0 || min_sy_f >= (float)sy1) continue;
        float min_sx_f = fminf(sx0, fminf(sx1, sx2));
        float max_sx_f = fmaxf(sx0, fmaxf(sx1, sx2));
        if (max_sx_f < 0.0f || min_sx_f >= (float)sw) continue;

        /* Signed area (screen +Y is down; CCW in world projects with negative area -> backface cull!) */
        float area = (sx1 - sx0) * (sy2_p - sy0_p) - (sy1_p - sy0_p) * (sx2 - sx0);
        if (fabsf(area) < 1e-4f) continue;
        /* Ensure we support both windings cleanly by checking view-dot-normal */
        Vec3 n0 = {norms[i0 * 3 + 0], norms[i0 * 3 + 1], norms[i0 * 3 + 2]};
        Vec3 n1 = {norms[i1 * 3 + 0], norms[i1 * 3 + 1], norms[i1 * 3 + 2]};
        Vec3 n2 = {norms[i2 * 3 + 0], norms[i2 * 3 + 1], norms[i2 * 3 + 2]};
        float inv_area = 1.0f / area;

        int32_t mid = tri_mats[ti];
        FastMat3D mat = (mid >= 0 && (uint32_t)mid < nmats)
            ? mats[mid]
            : (FastMat3D){0.5f, 0.5f, 0.5f, 1.0f, 0.0f, 0.5f};

        int bx0 = (int)floorf(min_sx_f);
        int bx1 = (int)ceilf(max_sx_f);
        int by0 = (int)floorf(min_sy_f);
        int by1 = (int)ceilf(max_sy_f);
        if (bx0 < 0) bx0 = 0; if (bx1 >= sw) bx1 = sw - 1;
        if (by0 < sy0) by0 = sy0; if (by1 >= sy1) by1 = sy1 - 1;

        float iz0 = 1.0f / z0, iz1 = 1.0f / z1, iz2 = 1.0f / z2;
        float e12_dx = sx2 - sx1, e12_dy = sy2_p - sy1_p;
        float e20_dx = sx0 - sx2, e20_dy = sy0_p - sy2_p;

        for (int py = by0; py <= by1; py++) {
            float fy = (float)py + 0.5f;
            size_t row = (size_t)(py - sy0) * (size_t)sw;
            for (int px = bx0; px <= bx1; px++) {
                float fx = (float)px + 0.5f;
                float w0 = (e12_dx * (fy - sy1_p) - e12_dy * (fx - sx1)) * inv_area;
                float w1 = (e20_dx * (fy - sy2_p) - e20_dy * (fx - sx2)) * inv_area;
                float w2 = 1.0f - w0 - w1;
                if (w0 < -1e-4f || w1 < -1e-4f || w2 < -1e-4f) continue;

                /* Perspective-correct depth interpolation */
                float iz = w0 * iz0 + w1 * iz1 + w2 * iz2;
                if (iz <= 1e-9f) continue;
                float depth = 1.0f / iz;
                size_t idx = row + (size_t)px;
                if (depth >= zbuf[idx]) continue;

                /* Perspective-correct normal & world pos */
                float bw0 = w0 * iz0 * depth;
                float bw1 = w1 * iz1 * depth;
                float bw2 = w2 * iz2 * depth;
                Vec3 wp = {
                    bw0 * p0.x + bw1 * p1.x + bw2 * p2.x,
                    bw0 * p0.y + bw1 * p1.y + bw2 * p2.y,
                    bw0 * p0.z + bw1 * p1.z + bw2 * p2.z
                };
                Vec3 N = v3_norm((Vec3){
                    bw0 * n0.x + bw1 * n1.x + bw2 * n2.x,
                    bw0 * n0.y + bw1 * n1.y + bw2 * n2.y,
                    bw0 * n0.z + bw1 * n1.z + bw2 * n2.z
                });
                Vec3 V = v3_norm(v3_sub(cam->eye, wp));
                if (v3_dot(N, V) < 0.0f) {
                    /* Double-sided fallback for thin geometry, keep outward normal facing camera */
                    N = v3_mul(N, -1.0f);
                }

                float sr, sg, sb;
                shade_pbr(N, V, mat.r, mat.g, mat.b, mat.metallic, mat.roughness, &sr, &sg, &sb);
                zbuf[idx] = depth;
                cbuf[idx * 4 + 0] = sr;
                cbuf[idx * 4 + 1] = sg;
                cbuf[idx * 4 + 2] = sb;
                cbuf[idx * 4 + 3] = 1.0f;
            }
        }
    }

    /* 3. 2x2 SSAA downsample into final RGBA8 band */
    int oh_band = out_y1 - out_y0;
    for (int oy = 0; oy < oh_band; oy++) {
        size_t r0 = (size_t)(oy * 2) * (size_t)sw;
        size_t r1 = (size_t)(oy * 2 + 1) * (size_t)sw;
        uint8_t *dst = out_rgba + (size_t)oy * (size_t)out_w * 4;
        for (int ox = 0; ox < out_w; ox++) {
            size_t i00 = (r0 + (size_t)(ox * 2)) * 4;
            size_t i10 = (r0 + (size_t)(ox * 2 + 1)) * 4;
            size_t i01 = (r1 + (size_t)(ox * 2)) * 4;
            size_t i11 = (r1 + (size_t)(ox * 2 + 1)) * 4;
            float a = 0.25f * (cbuf[i00 + 3] + cbuf[i10 + 3] + cbuf[i01 + 3] + cbuf[i11 + 3]);
            float r, g, b;
            if (bg->transparent_bg && a > 1e-4f) {
                /* Premultiplied average so transparent edges have zero dark halo */
                float inv_a = 0.25f / a;
                r = inv_a * (cbuf[i00]*cbuf[i00+3] + cbuf[i10]*cbuf[i10+3] + cbuf[i01]*cbuf[i01+3] + cbuf[i11]*cbuf[i11+3]);
                g = inv_a * (cbuf[i00+1]*cbuf[i00+3] + cbuf[i10+1]*cbuf[i10+3] + cbuf[i01+1]*cbuf[i01+3] + cbuf[i11+1]*cbuf[i11+3]);
                b = inv_a * (cbuf[i00+2]*cbuf[i00+3] + cbuf[i10+2]*cbuf[i10+3] + cbuf[i01+2]*cbuf[i01+3] + cbuf[i11+2]*cbuf[i11+3]);
            } else {
                r = 0.25f * (cbuf[i00 + 0] + cbuf[i10 + 0] + cbuf[i01 + 0] + cbuf[i11 + 0]);
                g = 0.25f * (cbuf[i00 + 1] + cbuf[i10 + 1] + cbuf[i01 + 1] + cbuf[i11 + 1]);
                b = 0.25f * (cbuf[i00 + 2] + cbuf[i10 + 2] + cbuf[i01 + 2] + cbuf[i11 + 2]);
            }
            dst[ox * 4 + 0] = f32_to_u8(r);
            dst[ox * 4 + 1] = f32_to_u8(g);
            dst[ox * 4 + 2] = f32_to_u8(b);
            dst[ox * 4 + 3] = f32_to_u8(a);
        }
    }

    free(cbuf);
    free(zbuf);
}

#endif
