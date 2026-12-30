/* Ultra-fast direct C11 SVG 1.1 emitter with register-pointer LUT formatting & zero extra copies */
#ifndef GERBER_FAST_SVG_H
#define GERBER_FAST_SVG_H

#include "_fast_core.h"

typedef struct {
    char *data;
    size_t len;
    size_t cap;
} StrBuf;

static inline void sb_init(StrBuf *sb, size_t init_cap) {
    sb->cap = init_cap < 4096 ? 4096 : init_cap;
    sb->data = (char *)malloc(sb->cap);
    sb->len = 0;
}

static inline void sb_free(StrBuf *sb) {
    free(sb->data);
    sb->data = NULL;
    sb->len = sb->cap = 0;
}

static inline void sb_reserve(StrBuf *sb, size_t extra) {
    if (__builtin_expect(sb->len + extra > sb->cap, 0)) {
        size_t nc = sb->cap * 2;
        while (nc < sb->len + extra) nc *= 2;
        sb->data = (char *)realloc(sb->data, nc);
        sb->cap = nc;
    }
}

static inline void sb_ch(StrBuf *sb, char c) {
    sb_reserve(sb, 1);
    sb->data[sb->len++] = c;
}

static inline void sb_mem(StrBuf *sb, const char *s, size_t n) {
    sb_reserve(sb, n);
    memcpy(sb->data + sb->len, s, n);
    sb->len += n;
}

#define SB_LIT(sb, lit) sb_mem((sb), (lit), sizeof(lit) - 1)

static inline void sb_cstr(StrBuf *sb, const char *s) {
    sb_mem(sb, s, strlen(s));
}

static const char GF_DIGITS2[201] =
    "00010203040506070809"
    "10111213141516171819"
    "20212223242526272829"
    "30313233343536373839"
    "40414243444546474849"
    "50515253545556575859"
    "60616263646566676869"
    "70717273747576777879"
    "80818283848586878889"
    "90919293949596979899";

/* Branch-minimal pointer-writing u64 formatter (caller guarantees >= 20 bytes) */
static inline char *wr_u64(char *w, uint64_t v) {
    if (v < 100) {
        if (v >= 10) {
            uint32_t r = (uint32_t)(v * 2);
            w[0] = GF_DIGITS2[r];
            w[1] = GF_DIGITS2[r + 1];
            return w + 2;
        }
        *w = (char)('0' + v);
        return w + 1;
    }
    if (v < 10000) {
        uint32_t hi = (uint32_t)(v / 100);
        uint32_t lo = (uint32_t)(v - hi * 100);
        if (hi >= 10) {
            w[0] = GF_DIGITS2[hi * 2]; w[1] = GF_DIGITS2[hi * 2 + 1]; w += 2;
        } else {
            *w++ = (char)('0' + hi);
        }
        w[0] = GF_DIGITS2[lo * 2]; w[1] = GF_DIGITS2[lo * 2 + 1];
        return w + 2;
    }
    char tmp[24];
    char *p = tmp + 24;
    while (v >= 100) {
        uint64_t q = v / 100;
        uint32_t r = (uint32_t)((v - q * 100) * 2);
        v = q;
        *--p = GF_DIGITS2[r + 1];
        *--p = GF_DIGITS2[r];
    }
    if (v >= 10) {
        uint32_t r = (uint32_t)(v * 2);
        *--p = GF_DIGITS2[r + 1];
        *--p = GF_DIGITS2[r];
    } else {
        *--p = (char)('0' + v);
    }
    size_t n = (size_t)((tmp + 24) - p);
    memcpy(w, p, n);
    return w + n;
}

/* ~5ns register-pointer fixed-point coordinate formatter (32-bit fast path < 4000mm, branchless tail) */
static inline char *wr_num(char *w, double v) {
    int neg = 0;
    if (v < 0.0) { neg = 1; v = -v; }
    if (v < 5e-7) {
        *w = '0';
        return w + 1;
    }
    if (neg) *w++ = '-';
    if (__builtin_expect(v < 4000.0, 1)) {
        uint32_t scaled = (uint32_t)(v * 1000000.0 + 0.5);
        uint32_t ip = scaled / 1000000u;
        uint32_t fp = scaled - ip * 1000000u;
        if (ip < 100u) {
            if (ip >= 10u) {
                w[0] = GF_DIGITS2[ip * 2]; w[1] = GF_DIGITS2[ip * 2 + 1]; w += 2;
            } else {
                *w++ = (char)('0' + ip);
            }
        } else {
            uint32_t hi = ip / 100u;
            uint32_t lo = ip - hi * 100u;
            if (hi >= 10u) {
                w[0] = GF_DIGITS2[hi * 2]; w[1] = GF_DIGITS2[hi * 2 + 1]; w += 2;
            } else {
                *w++ = (char)('0' + hi);
            }
            w[0] = GF_DIGITS2[lo * 2]; w[1] = GF_DIGITS2[lo * 2 + 1]; w += 2;
        }
        if (fp != 0u) {
            *w++ = '.';
            uint32_t hi = fp / 10000u;
            uint32_t rem = fp - hi * 10000u;
            w[0] = GF_DIGITS2[hi * 2];
            w[1] = GF_DIGITS2[hi * 2 + 1];
            if (rem == 0u) return w + 1 + (w[1] != '0');
            uint32_t mid = rem / 100u;
            uint32_t lo = rem - mid * 100u;
            w[2] = GF_DIGITS2[mid * 2];
            w[3] = GF_DIGITS2[mid * 2 + 1];
            if (lo == 0u) return w + 3 + (w[3] != '0');
            w[4] = GF_DIGITS2[lo * 2];
            w[5] = GF_DIGITS2[lo * 2 + 1];
            return w + 5 + (w[5] != '0');
        }
        return w;
    }
    if (__builtin_expect(v > 1e11, 0)) {
        int n = snprintf(w, 32, "%.6g", v);
        return n > 0 ? (w + n) : w;
    }
    uint64_t scaled = (uint64_t)(v * 1000000.0 + 0.5);
    uint64_t ip = scaled / 1000000ULL;
    uint32_t fp = (uint32_t)(scaled - ip * 1000000ULL);
    w = wr_u64(w, ip);
    if (fp != 0u) {
        *w++ = '.';
        uint32_t hi = fp / 10000u;
        uint32_t rem = fp - hi * 10000u;
        w[0] = GF_DIGITS2[hi * 2];
        w[1] = GF_DIGITS2[hi * 2 + 1];
        if (rem == 0u) return w + 1 + (w[1] != '0');
        uint32_t mid = rem / 100u;
        uint32_t lo = rem - mid * 100u;
        w[2] = GF_DIGITS2[mid * 2];
        w[3] = GF_DIGITS2[mid * 2 + 1];
        if (lo == 0u) return w + 3 + (w[3] != '0');
        w[4] = GF_DIGITS2[lo * 2];
        w[5] = GF_DIGITS2[lo * 2 + 1];
        return w + 5 + (w[5] != '0');
    }
    return w;
}

static inline void sb_u64(StrBuf *sb, uint64_t v) {
    sb_reserve(sb, 24);
    char *w = wr_u64(sb->data + sb->len, v);
    sb->len = (size_t)(w - sb->data);
}

static inline void sb_num(StrBuf *sb, double v) {
    sb_reserve(sb, 32);
    char *w = wr_num(sb->data + sb->len, v);
    sb->len = (size_t)(w - sb->data);
}

static inline char *wr_arc_cmd(char *w, double x1, double y1, double x2, double y2,
                               double cx, double cy, double r, int cw, int full) {
    char sf = cw ? '0' : '1';
    if (full) {
        double mx = 2.0 * cx - x1, my = 2.0 * cy - y1;
        *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
        memcpy(w, " 0 0 ", 5); w += 5; *w++ = sf; *w++ = ' ';
        w = wr_num(w, mx); *w++ = ' '; w = wr_num(w, my);
        *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
        memcpy(w, " 0 0 ", 5); w += 5; *w++ = sf; *w++ = ' ';
        w = wr_num(w, x1); *w++ = ' '; w = wr_num(w, y1);
        return w;
    }
    double sw = arc_sweep_c(x1, y1, x2, y2, cx, cy, cw, 0);
    char lf = (sw > M_PI + 1e-9) ? '1' : '0';
    *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
    w[0] = ' '; w[1] = '0'; w[2] = ' '; w[3] = lf; w[4] = ' '; w[5] = sf; w[6] = ' '; w += 7;
    w = wr_num(w, x2); *w++ = ' '; w = wr_num(w, y2);
    return w;
}

static inline void sb_circle_subpath(StrBuf *sb, double cx, double cy, double r) {
    sb_reserve(sb, 220);
    char *w = sb->data + sb->len;
    *w++ = 'M'; w = wr_num(w, cx - r); *w++ = ' '; w = wr_num(w, cy);
    *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
    memcpy(w, " 0 1 0 ", 7); w += 7; w = wr_num(w, cx + r); *w++ = ' '; w = wr_num(w, cy);
    *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
    memcpy(w, " 0 1 0 ", 7); w += 7; w = wr_num(w, cx - r); *w++ = ' '; w = wr_num(w, cy);
    *w++ = 'Z';
    sb->len = (size_t)(w - sb->data);
}

static inline void sb_rect_subpath(StrBuf *sb, double cx, double cy, double w_, double h_) {
    sb_reserve(sb, 140);
    double hw = 0.5 * w_, hh = 0.5 * h_;
    char *w = sb->data + sb->len;
    *w++ = 'M'; w = wr_num(w, cx - hw); *w++ = ' '; w = wr_num(w, cy - hh);
    *w++ = 'H'; w = wr_num(w, cx + hw);
    *w++ = 'V'; w = wr_num(w, cy + hh);
    *w++ = 'H'; w = wr_num(w, cx - hw);
    *w++ = 'Z';
    sb->len = (size_t)(w - sb->data);
}

static inline void sb_obround_subpath(StrBuf *sb, double cx, double cy, double w_, double h_) {
    if (fabs(w_ - h_) <= 1e-7) {
        sb_circle_subpath(sb, cx, cy, 0.5 * w_);
        return;
    }
    sb_reserve(sb, 320);
    double hw = 0.5 * w_, hh = 0.5 * h_;
    char *w = sb->data + sb->len;
    if (w_ > h_) {
        double r = hh, lx = cx - (hw - r), rx = cx + (hw - r), by = cy - r, ty = cy + r;
        *w++ = 'M'; w = wr_num(w, lx); *w++ = ' '; w = wr_num(w, by);
        *w++ = 'L'; w = wr_num(w, rx); *w++ = ' '; w = wr_num(w, by);
        *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
        memcpy(w, " 0 0 1 ", 7); w += 7; w = wr_num(w, rx); *w++ = ' '; w = wr_num(w, ty);
        *w++ = 'L'; w = wr_num(w, lx); *w++ = ' '; w = wr_num(w, ty);
        *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
        memcpy(w, " 0 0 1 ", 7); w += 7; w = wr_num(w, lx); *w++ = ' '; w = wr_num(w, by);
        *w++ = 'Z';
    } else {
        double r = hw, by = cy - (hh - r), ty = cy + (hh - r), lx = cx - r, rx = cx + r;
        *w++ = 'M'; w = wr_num(w, rx); *w++ = ' '; w = wr_num(w, by);
        *w++ = 'L'; w = wr_num(w, rx); *w++ = ' '; w = wr_num(w, ty);
        *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
        memcpy(w, " 0 0 1 ", 7); w += 7; w = wr_num(w, lx); *w++ = ' '; w = wr_num(w, ty);
        *w++ = 'L'; w = wr_num(w, lx); *w++ = ' '; w = wr_num(w, by);
        *w++ = 'A'; w = wr_num(w, r); *w++ = ' '; w = wr_num(w, r);
        memcpy(w, " 0 0 1 ", 7); w += 7; w = wr_num(w, rx); *w++ = ' '; w = wr_num(w, by);
        *w++ = 'Z';
    }
    sb->len = (size_t)(w - sb->data);
}

static inline void sb_hole_subpath(StrBuf *sb, double cx, double cy, double hw, double hh) {
    if (hw <= GF_EPS) return;
    if (hh > GF_EPS) sb_rect_subpath(sb, cx, cy, hw, hh);
    else sb_circle_subpath(sb, cx, cy, 0.5 * hw);
}

static inline void sb_rotated_rect_hole(StrBuf *sb, double cx, double cy, double hw, double hh, double rot) {
    sb_reserve(sb, 180);
    double rad = rot * GF_DEG2RAD, co = cos(rad), si = sin(rad);
    double rhw = 0.5 * hw, rhh = 0.5 * hh;
    double us[4] = {-rhw, rhw, rhw, -rhw}, vs[4] = {-rhh, -rhh, rhh, rhh};
    char *w = sb->data + sb->len;
    for (int k = 0; k < 4; k++) {
        *w++ = (k == 0) ? 'M' : 'L';
        w = wr_num(w, cx + us[k] * co - vs[k] * si);
        *w++ = ' ';
        w = wr_num(w, cy + us[k] * si + vs[k] * co);
    }
    *w++ = 'Z';
    sb->len = (size_t)(w - sb->data);
}

static void svg_emit_ops(
    const FastLayer *L,
    const FastOp *ops, uint32_t nops,
    const char *dark_col, const char *clear_col,
    int layer_idx,
    StrBuf *out
) {
    int in_stroke = 0;
    double stroke_w = -1.0;
    const char *stroke_col = NULL;
    double stroke_lx = 0.0, stroke_ly = 0.0;
    int has_last = 0;

    size_t dark_len = strlen(dark_col);
    size_t clear_len = strlen(clear_col);

    #define FLUSH_STROKE() do { \
        if (in_stroke) { \
            size_t _scl = (stroke_col == dark_col) ? dark_len : clear_len; \
            sb_reserve(out, _scl + 112); \
            char *_w = out->data + out->len; \
            memcpy(_w, "\" fill=\"none\" stroke=\"", 22); _w += 22; \
            memcpy(_w, stroke_col, _scl); _w += _scl; \
            memcpy(_w, "\" stroke-width=\"", 16); _w += 16; \
            _w = wr_num(_w, stroke_w); \
            memcpy(_w, "\" stroke-linecap=\"round\" stroke-linejoin=\"round\"/>", 50); _w += 50; \
            out->len = (size_t)(_w - out->data); \
            in_stroke = 0; stroke_w = -1.0; stroke_col = NULL; has_last = 0; \
        } \
    } while (0)

    for (uint32_t i = 0; i < nops; i++) {
        const FastOp *op = &ops[i];
        const char *col = op->pol ? dark_col : clear_col;
        size_t col_len = op->pol ? dark_len : clear_len;

        if (op->kind == OP_LINE) {
            double diam = op->d4;
            if (diam <= GF_EPS) continue;
            if (!in_stroke || diam != stroke_w || col != stroke_col) {
                FLUSH_STROKE();
                SB_LIT(out, "<path d=\"");
                in_stroke = 1; stroke_w = diam; stroke_col = col; has_last = 0;
            }
            sb_reserve(out, 140);
            char *w = out->data + out->len;
            if (!has_last || fabs(op->d0 - stroke_lx) > 1e-7 || fabs(op->d1 - stroke_ly) > 1e-7) {
                *w++ = 'M'; w = wr_num(w, op->d0); *w++ = ' '; w = wr_num(w, op->d1);
            }
            if (fabs(op->d3 - op->d1) < 5e-7) {
                *w++ = 'H'; w = wr_num(w, op->d2);
            } else if (fabs(op->d2 - op->d0) < 5e-7) {
                *w++ = 'V'; w = wr_num(w, op->d3);
            } else {
                *w++ = 'L'; w = wr_num(w, op->d2); *w++ = ' '; w = wr_num(w, op->d3);
            }
            out->len = (size_t)(w - out->data);
            stroke_lx = op->d2; stroke_ly = op->d3; has_last = 1;
            continue;
        }

        if (op->kind == OP_ARC) {
            double diam = op->d7;
            if (diam <= GF_EPS) continue;
            if (!in_stroke || diam != stroke_w || col != stroke_col) {
                FLUSH_STROKE();
                SB_LIT(out, "<path d=\"");
                in_stroke = 1; stroke_w = diam; stroke_col = col; has_last = 0;
            }
            sb_reserve(out, 260);
            char *w = out->data + out->len;
            if (!has_last || fabs(op->d0 - stroke_lx) > 1e-7 || fabs(op->d1 - stroke_ly) > 1e-7) {
                *w++ = 'M'; w = wr_num(w, op->d0); *w++ = ' '; w = wr_num(w, op->d1);
            }
            int cw = (op->flags & ARC_CW) != 0, full = (op->flags & ARC_FULL) != 0;
            w = wr_arc_cmd(w, op->d0, op->d1, op->d2, op->d3, op->d4, op->d5, op->d6, cw, full);
            out->len = (size_t)(w - out->data);
            stroke_lx = full ? op->d0 : op->d2;
            stroke_ly = full ? op->d1 : op->d3;
            has_last = 1;
            continue;
        }

        FLUSH_STROKE();

        if (op->kind == OP_REGION) {
            const ContourSpan *cs = L->contours + op->idx;
            for (uint32_t ci = 0; ci < op->count; ci++) {
                uint32_t sc = cs[ci].seg_count;
                if (sc == 0) continue;
                if (__builtin_expect(cs[ci].is_poly, 1)) {
                    const Pt2D *pts = L->pts + cs[ci].seg_start;
                    sb_reserve(out, (size_t)sc * 40 + col_len + 80);
                    char *w = out->data + out->len;
                    memcpy(w, "<path d=\"M", 10); w += 10;
                    double lx = pts[0].x, ly = pts[0].y;
                    w = wr_num(w, lx); *w++ = ' '; w = wr_num(w, ly);
                    for (uint32_t k = 1; k < sc; k++) {
                        double x = pts[k].x, y = pts[k].y;
                        if (fabs(y - ly) < 5e-7) {
                            *w++ = 'H'; w = wr_num(w, x);
                        } else if (fabs(x - lx) < 5e-7) {
                            *w++ = 'V'; w = wr_num(w, y);
                        } else {
                            *w++ = 'L'; w = wr_num(w, x); *w++ = ' '; w = wr_num(w, y);
                        }
                        lx = x; ly = y;
                    }
                    memcpy(w, "Z\" fill=\"", 9); w += 9;
                    memcpy(w, col, col_len); w += col_len;
                    memcpy(w, "\" fill-rule=\"nonzero\"/>", 23); w += 23;
                    out->len = (size_t)(w - out->data);
                    continue;
                }
                const ContourSeg *segs = L->segs + cs[ci].seg_start;
                /* Reserve once for the entire contour — ZERO checks in inner loop! */
                sb_reserve(out, (size_t)sc * 160 + col_len + 128);
                char *w = out->data + out->len;
                memcpy(w, "<path d=\"M", 10); w += 10;
                w = wr_num(w, segs[0].x1); *w++ = ' '; w = wr_num(w, segs[0].y1);
                double lx = segs[0].x1, ly = segs[0].y1;
                for (uint32_t si = 0; si < sc; si++) {
                    const ContourSeg *sg = &segs[si];
                    if (__builtin_expect(fabs(sg->x1 - lx) > 1e-6 || fabs(sg->y1 - ly) > 1e-6, 0)) {
                        *w++ = 'M'; w = wr_num(w, sg->x1); *w++ = ' '; w = wr_num(w, sg->y1);
                    }
                    if (__builtin_expect(!sg->is_arc, 1)) {
                        if (fabs(sg->y2 - sg->y1) < 5e-7) {
                            *w++ = 'H'; w = wr_num(w, sg->x2);
                        } else if (fabs(sg->x2 - sg->x1) < 5e-7) {
                            *w++ = 'V'; w = wr_num(w, sg->y2);
                        } else {
                            *w++ = 'L'; w = wr_num(w, sg->x2); *w++ = ' '; w = wr_num(w, sg->y2);
                        }
                        lx = sg->x2; ly = sg->y2;
                    } else {
                        int cw = (sg->flags & ARC_CW) != 0, full = (sg->flags & ARC_FULL) != 0;
                        w = wr_arc_cmd(w, sg->x1, sg->y1, sg->x2, sg->y2, sg->cx, sg->cy, sg->r, cw, full);
                        lx = full ? sg->x1 : sg->x2;
                        ly = full ? sg->y1 : sg->y2;
                    }
                }
                memcpy(w, "Z\" fill=\"", 9); w += 9;
                memcpy(w, col, col_len); w += col_len;
                memcpy(w, "\" fill-rule=\"nonzero\"/>", 23); w += 23;
                out->len = (size_t)(w - out->data);
            }
        } else if (op->kind == OP_CIRCLE) {
            double x = op->d0, y = op->d1, diam = op->d2, hw = op->d3, hh = op->d4, rot = op->d5;
            if (diam <= GF_EPS) continue;
            double r = 0.5 * diam;
            if (hw <= GF_EPS) {
                sb_reserve(out, col_len + 140);
                char *w = out->data + out->len;
                memcpy(w, "<circle cx=\"", 12); w += 12; w = wr_num(w, x);
                memcpy(w, "\" cy=\"", 6); w += 6; w = wr_num(w, y);
                memcpy(w, "\" r=\"", 5); w += 5; w = wr_num(w, r);
                memcpy(w, "\" fill=\"", 8); w += 8; memcpy(w, col, col_len); w += col_len;
                memcpy(w, "\"/>", 3); w += 3;
                out->len = (size_t)(w - out->data);
            } else {
                SB_LIT(out, "<path d=\"");
                sb_circle_subpath(out, x, y, r);
                sb_hole_subpath(out, x, y, hw, hh);
                SB_LIT(out, "\" fill=\""); sb_mem(out, col, col_len);
                SB_LIT(out, "\" fill-rule=\"evenodd\"");
                if (hh > GF_EPS && fabs(rot) > GF_EPS) {
                    SB_LIT(out, " transform=\"rotate("); sb_num(out, rot);
                    sb_ch(out, ' '); sb_num(out, x); sb_ch(out, ' '); sb_num(out, y); SB_LIT(out, ")\"");
                }
                SB_LIT(out, "/>");
            }
        } else if (op->kind == OP_RECT) {
            double x = op->d0, y = op->d1, rw = op->d2, rh = op->d3, hw = op->d4, hh = op->d5, rot = op->d6;
            if (rw <= GF_EPS || rh <= GF_EPS) continue;
            if (hw <= GF_EPS) {
                sb_reserve(out, col_len + 260);
                char *w = out->data + out->len;
                memcpy(w, "<rect x=\"", 9); w += 9; w = wr_num(w, x - 0.5 * rw);
                memcpy(w, "\" y=\"", 5); w += 5; w = wr_num(w, y - 0.5 * rh);
                memcpy(w, "\" width=\"", 9); w += 9; w = wr_num(w, rw);
                memcpy(w, "\" height=\"", 10); w += 10; w = wr_num(w, rh);
                memcpy(w, "\" fill=\"", 8); w += 8; memcpy(w, col, col_len); w += col_len;
                *w++ = '"';
                if (fabs(rot) > GF_EPS) {
                    memcpy(w, " transform=\"rotate(", 19); w += 19;
                    w = wr_num(w, rot); *w++ = ' '; w = wr_num(w, x); *w++ = ' '; w = wr_num(w, y);
                    w[0] = ')'; w[1] = '"'; w += 2;
                }
                w[0] = '/'; w[1] = '>'; w += 2;
                out->len = (size_t)(w - out->data);
            } else {
                SB_LIT(out, "<path d=\"");
                sb_rect_subpath(out, x, y, rw, rh);
                sb_hole_subpath(out, x, y, hw, hh);
                SB_LIT(out, "\" fill=\""); sb_mem(out, col, col_len);
                SB_LIT(out, "\" fill-rule=\"evenodd\"");
                if (fabs(rot) > GF_EPS) {
                    SB_LIT(out, " transform=\"rotate("); sb_num(out, rot);
                    sb_ch(out, ' '); sb_num(out, x); sb_ch(out, ' '); sb_num(out, y); SB_LIT(out, ")\"");
                }
                SB_LIT(out, "/>");
            }
        } else if (op->kind == OP_OBROUND) {
            double x = op->d0, y = op->d1, ow = op->d2, oh = op->d3, hw = op->d4, hh = op->d5, rot = op->d6;
            if (ow <= GF_EPS || oh <= GF_EPS) continue;
            if (hw <= GF_EPS) {
                if (fabs(ow - oh) <= 1e-7) {
                    sb_reserve(out, col_len + 140);
                    char *w = out->data + out->len;
                    memcpy(w, "<circle cx=\"", 12); w += 12; w = wr_num(w, x);
                    memcpy(w, "\" cy=\"", 6); w += 6; w = wr_num(w, y);
                    memcpy(w, "\" r=\"", 5); w += 5; w = wr_num(w, 0.5 * ow);
                    memcpy(w, "\" fill=\"", 8); w += 8; memcpy(w, col, col_len); w += col_len;
                    memcpy(w, "\"/>", 3); w += 3;
                    out->len = (size_t)(w - out->data);
                } else {
                    double rx = 0.5 * (ow < oh ? ow : oh);
                    sb_reserve(out, col_len + 320);
                    char *w = out->data + out->len;
                    memcpy(w, "<rect x=\"", 9); w += 9; w = wr_num(w, x - 0.5 * ow);
                    memcpy(w, "\" y=\"", 5); w += 5; w = wr_num(w, y - 0.5 * oh);
                    memcpy(w, "\" width=\"", 9); w += 9; w = wr_num(w, ow);
                    memcpy(w, "\" height=\"", 10); w += 10; w = wr_num(w, oh);
                    memcpy(w, "\" rx=\"", 6); w += 6; w = wr_num(w, rx);
                    memcpy(w, "\" ry=\"", 6); w += 6; w = wr_num(w, rx);
                    memcpy(w, "\" fill=\"", 8); w += 8; memcpy(w, col, col_len); w += col_len;
                    *w++ = '"';
                    if (fabs(rot) > GF_EPS) {
                        memcpy(w, " transform=\"rotate(", 19); w += 19;
                        w = wr_num(w, rot); *w++ = ' '; w = wr_num(w, x); *w++ = ' '; w = wr_num(w, y);
                        w[0] = ')'; w[1] = '"'; w += 2;
                    }
                    w[0] = '/'; w[1] = '>'; w += 2;
                    out->len = (size_t)(w - out->data);
                }
            } else {
                SB_LIT(out, "<path d=\"");
                sb_obround_subpath(out, x, y, ow, oh);
                sb_hole_subpath(out, x, y, hw, hh);
                SB_LIT(out, "\" fill=\""); sb_mem(out, col, col_len);
                SB_LIT(out, "\" fill-rule=\"evenodd\"");
                if (fabs(rot) > GF_EPS) {
                    SB_LIT(out, " transform=\"rotate("); sb_num(out, rot);
                    sb_ch(out, ' '); sb_num(out, x); sb_ch(out, ' '); sb_num(out, y); SB_LIT(out, ")\"");
                }
                SB_LIT(out, "/>");
            }
        } else if (op->kind == OP_POLY) {
            double x = op->d0, y = op->d1, diam = op->d2, rot = op->d3, hw = op->d4, hh = op->d5;
            uint32_t nv = op->count;
            if (diam <= GF_EPS || nv < 3) continue;
            double r = 0.5 * diam, base = rot * GF_DEG2RAD, step = GF_TWO_PI / (double)nv;
            sb_reserve(out, (size_t)nv * 70 + 64);
            char *w = out->data + out->len;
            memcpy(w, "<path d=\"", 9); w += 9;
            for (uint32_t k = 0; k < nv; k++) {
                double ang = base + k * step;
                *w++ = (k == 0) ? 'M' : 'L';
                w = wr_num(w, x + r * cos(ang)); *w++ = ' '; w = wr_num(w, y + r * sin(ang));
            }
            *w++ = 'Z';
            out->len = (size_t)(w - out->data);
            if (hw > GF_EPS) {
                if (hh > GF_EPS && fabs(rot) > GF_EPS) sb_rotated_rect_hole(out, x, y, hw, hh, rot);
                else sb_hole_subpath(out, x, y, hw, hh);
                SB_LIT(out, "\" fill=\""); sb_mem(out, col, col_len); SB_LIT(out, "\" fill-rule=\"evenodd\"/>");
            } else {
                SB_LIT(out, "\" fill=\""); sb_mem(out, col, col_len); SB_LIT(out, "\"/>");
            }
        } else if (op->kind == OP_POLYGON) {
            if (op->count < 3) continue;
            const Pt2D *pts = L->pts + op->idx;
            sb_reserve(out, (size_t)op->count * 70 + col_len + 64);
            char *w = out->data + out->len;
            memcpy(w, "<path d=\"", 9); w += 9;
            for (uint32_t k = 0; k < op->count; k++) {
                *w++ = (k == 0) ? 'M' : 'L';
                w = wr_num(w, pts[k].x); *w++ = ' '; w = wr_num(w, pts[k].y);
            }
            *w++ = 'Z';
            double hw = op->d2, hh = op->d3, rot = op->d4;
            if (hw <= GF_EPS) {
                memcpy(w, "\" fill=\"", 8); w += 8;
                memcpy(w, col, col_len); w += col_len;
                memcpy(w, "\" fill-rule=\"nonzero\"/>", 23); w += 23;
                out->len = (size_t)(w - out->data);
            } else {
                out->len = (size_t)(w - out->data);
                if (hh > GF_EPS && fabs(rot) > GF_EPS) sb_rotated_rect_hole(out, op->d0, op->d1, hw, hh, rot);
                else sb_hole_subpath(out, op->d0, op->d1, hw, hh);
                SB_LIT(out, "\" fill=\""); sb_mem(out, col, col_len); SB_LIT(out, "\" fill-rule=\"evenodd\"/>");
            }
        } else if (op->kind == OP_MACRO_MASKED) {
            if (op->idx >= L->mmacros_len) continue;
            const MaskedMacroEntry *me = &L->mmacros[op->idx];
            if (!me->has_bbox) continue;
            double mw0 = me->max_x - me->min_x, mh0 = me->max_y - me->min_y;
            double pad = 1e-3 * fmax(1.0, fmax(mw0, mh0));
            double mx = me->min_x - pad, my = me->min_y - pad;
            double mw = mw0 + 2.0 * pad, mh = mh0 + 2.0 * pad;
            SB_LIT(out, "<g transform=\"matrix(");
            sb_num(out, op->d2); sb_ch(out, ' '); sb_num(out, op->d4); sb_ch(out, ' ');
            sb_num(out, op->d3); sb_ch(out, ' '); sb_num(out, op->d5); sb_ch(out, ' ');
            sb_num(out, op->d0); sb_ch(out, ' '); sb_num(out, op->d1);
            SB_LIT(out, ")\"><rect x=\""); sb_num(out, mx);
            SB_LIT(out, "\" y=\""); sb_num(out, my);
            SB_LIT(out, "\" width=\""); sb_num(out, mw);
            SB_LIT(out, "\" height=\""); sb_num(out, mh);
            SB_LIT(out, "\" fill=\""); sb_mem(out, col, col_len);
            SB_LIT(out, "\" mask=\"url(#L"); sb_u64(out, (uint64_t)layer_idx);
            SB_LIT(out, "_m"); sb_u64(out, (uint64_t)op->idx);
            SB_LIT(out, ")\"/></g>");
        }
    }
    FLUSH_STROKE();
    #undef FLUSH_STROKE
}

typedef struct {
    const FastLayer *layer;
    const char *color;
    double opacity;
} SvgLayerSpec;

static void render_layers_svg_c(
    const SvgLayerSpec *specs, int nspecs,
    int has_explicit_bbox, double bx0, double by0, double bx1, double by1,
    double max_height, const char *background,
    double margin_mm, int mirrored, int has_scale_override, double scale_override,
    StrBuf *out
) {
    BBox bb = {0, 0, 0, 0, 0};
    int any_defs = 0;
    size_t est_total = 4096;
    for (int i = 0; i < nspecs; i++) {
        const FastLayer *L = specs[i].layer;
        if (!has_explicit_bbox && L->has_bbox) bb_expand(&bb, L->min_x, L->min_y, L->max_x, L->max_y);
        if (L->mmacros_len > 0 || L->has_clear || L->image_polarity == 0) any_defs = 1;
        est_total += (size_t)L->ops_len * 48 + (size_t)L->segs_len * 26 + (size_t)L->pts_len * 24;
    }
    if (has_explicit_bbox) bb_expand(&bb, bx0, by0, bx1, by1);
    if (!bb.valid) bb_expand(&bb, 0.0, 0.0, 10.0, 10.0);

    double min_x = bb.min_x - margin_mm, min_y = bb.min_y - margin_mm;
    double max_x = bb.max_x + margin_mm, max_y = bb.max_y + margin_mm;
    double w_mm = max_x - min_x, h_mm = max_y - min_y;

    if (w_mm < 1e-6 && h_mm < 1e-6) {
        min_x -= 0.5; max_x += 0.5; min_y -= 0.5; max_y += 0.5;
        w_mm = 1.0; h_mm = 1.0;
    } else if (w_mm < 1e-6) {
        double p = 0.05 * h_mm; min_x -= p; max_x += p; w_mm = max_x - min_x;
    } else if (h_mm < 1e-6) {
        double p = 0.05 * w_mm; min_y -= p; max_y += p; h_mm = max_y - min_y;
    }

    double sc = has_scale_override ? scale_override : (h_mm > 0.0 ? max_height / h_mm : 1.0);
    double w_px = w_mm * sc, h_px = h_mm * sc;

    /* Fast path: ZERO <defs> -> write header + body straight into `out` (zero extra alloc/memcpy!) */
    if (!any_defs) {
        sb_init(out, est_total);
        SB_LIT(out, "<?xml version=\"1.0\" encoding=\"utf-8\"?>"
                    "<svg xmlns=\"http://www.w3.org/2000/svg\" version=\"1.1\" width=\"");
        sb_num(out, w_px);
        SB_LIT(out, "\" height=\""); sb_num(out, h_px);
        SB_LIT(out, "\" viewBox=\"");
        sb_num(out, min_x); sb_ch(out, ' '); sb_num(out, -max_y);
        sb_ch(out, ' '); sb_num(out, w_mm); sb_ch(out, ' '); sb_num(out, h_mm);
        SB_LIT(out, "\">");
        if (background != NULL) {
            SB_LIT(out, "<rect x=\""); sb_num(out, min_x);
            SB_LIT(out, "\" y=\""); sb_num(out, -max_y);
            SB_LIT(out, "\" width=\""); sb_num(out, w_mm);
            SB_LIT(out, "\" height=\""); sb_num(out, h_mm);
            SB_LIT(out, "\" fill=\""); sb_cstr(out, background); SB_LIT(out, "\"/>");
        }
        if (mirrored) {
            SB_LIT(out, "<g transform=\"translate("); sb_num(out, min_x + max_x);
            SB_LIT(out, " 0) scale(-1 -1)\">");
        } else {
            SB_LIT(out, "<g transform=\"scale(1 -1)\">");
        }
        for (int i = 0; i < nspecs; i++) {
            const FastLayer *L = specs[i].layer;
            if (L->ops_len == 0) continue;
            int has_op = specs[i].opacity < 1.0 - 1e-6;
            if (has_op) { SB_LIT(out, "<g opacity=\""); sb_num(out, specs[i].opacity); SB_LIT(out, "\">"); }
            svg_emit_ops(L, L->ops, L->ops_len, specs[i].color, "none", i, out);
            if (has_op) SB_LIT(out, "</g>");
        }
        SB_LIT(out, "</g></svg>");
        return;
    }

    StrBuf defs, body;
    sb_init(&defs, est_total / 2 + 4096);
    sb_init(&body, est_total / 2 + 4096);

    for (int i = 0; i < nspecs; i++) {
        const FastLayer *L = specs[i].layer;
        if (L->ops_len == 0 && L->image_polarity == 1) continue;

        for (uint32_t mid = 0; mid < L->mmacros_len; mid++) {
            const MaskedMacroEntry *me = &L->mmacros[mid];
            if (!me->has_bbox) continue;
            double mw0 = me->max_x - me->min_x, mh0 = me->max_y - me->min_y;
            double pad = 1e-3 * fmax(1.0, fmax(mw0, mh0));
            double mx = me->min_x - pad, my = me->min_y - pad;
            double mw = mw0 + 2.0 * pad, mh = mh0 + 2.0 * pad;
            SB_LIT(&defs, "<mask id=\"L"); sb_u64(&defs, (uint64_t)i);
            SB_LIT(&defs, "_m"); sb_u64(&defs, (uint64_t)mid);
            SB_LIT(&defs, "\" maskUnits=\"userSpaceOnUse\" x=\""); sb_num(&defs, mx);
            SB_LIT(&defs, "\" y=\""); sb_num(&defs, my);
            SB_LIT(&defs, "\" width=\""); sb_num(&defs, mw);
            SB_LIT(&defs, "\" height=\""); sb_num(&defs, mh);
            SB_LIT(&defs, "\"><rect x=\""); sb_num(&defs, mx);
            SB_LIT(&defs, "\" y=\""); sb_num(&defs, my);
            SB_LIT(&defs, "\" width=\""); sb_num(&defs, mw);
            SB_LIT(&defs, "\" height=\""); sb_num(&defs, mh);
            SB_LIT(&defs, "\" fill=\"black\"/>");
            svg_emit_ops(L, L->mops + me->op_start, me->op_count, "white", "black", i, &defs);
            SB_LIT(&defs, "</mask>");
        }

        int needs_mask = L->has_clear || (L->image_polarity == 0);
        int has_op = specs[i].opacity < 1.0 - 1e-6;

        if (!needs_mask) {
            if (has_op) { SB_LIT(&body, "<g opacity=\""); sb_num(&body, specs[i].opacity); SB_LIT(&body, "\">"); }
            svg_emit_ops(L, L->ops, L->ops_len, specs[i].color, "none", i, &body);
            if (has_op) SB_LIT(&body, "</g>");
        } else {
            double pad = 0.01 * fmax(w_mm, h_mm);
            double vx = min_x - pad, vy = min_y - pad, vw = w_mm + 2.0 * pad, vh = h_mm + 2.0 * pad;
            const char *init_fill = (L->image_polarity == 0) ? "white" : "black";
            const char *dcol = (L->image_polarity == 0) ? "black" : "white";
            const char *ccol = (L->image_polarity == 0) ? "white" : "black";

            SB_LIT(&defs, "<mask id=\"L"); sb_u64(&defs, (uint64_t)i);
            SB_LIT(&defs, "__mask\" maskUnits=\"userSpaceOnUse\" x=\""); sb_num(&defs, vx);
            SB_LIT(&defs, "\" y=\""); sb_num(&defs, vy);
            SB_LIT(&defs, "\" width=\""); sb_num(&defs, vw);
            SB_LIT(&defs, "\" height=\""); sb_num(&defs, vh);
            SB_LIT(&defs, "\"><rect x=\""); sb_num(&defs, vx);
            SB_LIT(&defs, "\" y=\""); sb_num(&defs, vy);
            SB_LIT(&defs, "\" width=\""); sb_num(&defs, vw);
            SB_LIT(&defs, "\" height=\""); sb_num(&defs, vh);
            SB_LIT(&defs, "\" fill=\""); sb_cstr(&defs, init_fill); SB_LIT(&defs, "\"/>");
            svg_emit_ops(L, L->ops, L->ops_len, dcol, ccol, i, &defs);
            SB_LIT(&defs, "</mask>");

            SB_LIT(&body, "<rect x=\""); sb_num(&body, vx);
            SB_LIT(&body, "\" y=\""); sb_num(&body, vy);
            SB_LIT(&body, "\" width=\""); sb_num(&body, vw);
            SB_LIT(&body, "\" height=\""); sb_num(&body, vh);
            SB_LIT(&body, "\" fill=\""); sb_cstr(&body, specs[i].color); sb_ch(&body, '"');
            if (has_op) { SB_LIT(&body, " opacity=\""); sb_num(&body, specs[i].opacity); sb_ch(&body, '"'); }
            SB_LIT(&body, " mask=\"url(#L"); sb_u64(&body, (uint64_t)i); SB_LIT(&body, "__mask)\"/>");
        }
    }

    sb_init(out, defs.len + body.len + 512);
    SB_LIT(out, "<?xml version=\"1.0\" encoding=\"utf-8\"?>"
                "<svg xmlns=\"http://www.w3.org/2000/svg\" version=\"1.1\" width=\"");
    sb_num(out, w_px);
    SB_LIT(out, "\" height=\""); sb_num(out, h_px);
    SB_LIT(out, "\" viewBox=\"");
    sb_num(out, min_x); sb_ch(out, ' '); sb_num(out, -max_y);
    sb_ch(out, ' '); sb_num(out, w_mm); sb_ch(out, ' '); sb_num(out, h_mm);
    SB_LIT(out, "\">");
    if (defs.len > 0) {
        SB_LIT(out, "<defs>");
        sb_mem(out, defs.data, defs.len);
        SB_LIT(out, "</defs>");
    }
    if (background != NULL) {
        SB_LIT(out, "<rect x=\""); sb_num(out, min_x);
        SB_LIT(out, "\" y=\""); sb_num(out, -max_y);
        SB_LIT(out, "\" width=\""); sb_num(out, w_mm);
        SB_LIT(out, "\" height=\""); sb_num(out, h_mm);
        SB_LIT(out, "\" fill=\""); sb_cstr(out, background); SB_LIT(out, "\"/>");
    }
    if (mirrored) {
        SB_LIT(out, "<g transform=\"translate("); sb_num(out, min_x + max_x);
        SB_LIT(out, " 0) scale(-1 -1)\">");
    } else {
        SB_LIT(out, "<g transform=\"scale(1 -1)\">");
    }
    sb_mem(out, body.data, body.len);
    SB_LIT(out, "</g></svg>");

    sb_free(&defs);
    sb_free(&body);
}

#endif
