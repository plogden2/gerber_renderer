/* Core data structures, arena pools, math, affine transforms, and macro evaluator for _fast.c */
#ifndef GERBER_FAST_CORE_H
#define GERBER_FAST_CORE_H

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef M_PI
#define M_PI 3.14159265358979323846
#endif

#define GF_TWO_PI (2.0 * M_PI)
#define GF_HALF_PI (0.5 * M_PI)
#define GF_DEG2RAD (M_PI / 180.0)
#define GF_RAD2DEG (180.0 / M_PI)
#define GF_EPS 1e-9

enum {
    OP_LINE = 0,
    OP_ARC = 1,
    OP_CIRCLE = 2,
    OP_RECT = 3,
    OP_OBROUND = 4,
    OP_POLY = 5,
    OP_POLYGON = 6,
    OP_REGION = 7,
    OP_MACRO_MASKED = 8
};

enum {
    ARC_CW = 1,
    ARC_FULL = 2
};

typedef struct {
    double a, b, c, d, e, f;
} Affine2D;

static inline Affine2D aff_identity(void) {
    Affine2D m = {1.0, 0.0, 0.0, 1.0, 0.0, 0.0};
    return m;
}

static inline bool aff_is_identity(const Affine2D *m) {
    return fabs(m->a - 1.0) < GF_EPS && fabs(m->b) < GF_EPS &&
           fabs(m->c) < GF_EPS && fabs(m->d - 1.0) < GF_EPS &&
           fabs(m->e) < GF_EPS && fabs(m->f) < GF_EPS;
}

static inline double aff_det(const Affine2D *m) {
    return m->a * m->d - m->b * m->c;
}

static inline bool aff_uniform_scale(const Affine2D *m, double *out_scale) {
    double sx = hypot(m->a, m->c);
    double sy = hypot(m->b, m->d);
    double dot = m->a * m->b + m->c * m->d;
    double mx = sx > sy ? sx : sy;
    if (mx < 1.0) mx = 1.0;
    double prod = sx * sy;
    if (prod < 1.0) prod = 1.0;
    if (fabs(sx - sy) <= 1e-7 * mx && fabs(dot) <= 1e-7 * prod) {
        *out_scale = sx;
        return true;
    }
    return false;
}

static inline Affine2D aff_compose(const Affine2D *m1, const Affine2D *m2) {
    Affine2D r;
    r.a = m1->a * m2->a + m1->b * m2->c;
    r.b = m1->a * m2->b + m1->b * m2->d;
    r.c = m1->c * m2->a + m1->d * m2->c;
    r.d = m1->c * m2->b + m1->d * m2->d;
    r.e = m1->a * m2->e + m1->b * m2->f + m1->e;
    r.f = m1->c * m2->e + m1->d * m2->f + m1->f;
    return r;
}

static inline Affine2D aff_translation(double tx, double ty) {
    Affine2D m = {1.0, 0.0, 0.0, 1.0, tx, ty};
    return m;
}

static inline Affine2D aff_rotation(double deg) {
    if (deg == 0.0) return aff_identity();
    double rad = deg * GF_DEG2RAD;
    double co = cos(rad), si = sin(rad);
    Affine2D m = {co, -si, si, co, 0.0, 0.0};
    return m;
}

static inline Affine2D aff_scale(double sx, double sy) {
    Affine2D m = {sx, 0.0, 0.0, sy, 0.0, 0.0};
    return m;
}

/* mirror: 0=N, 1=X, 2=Y, 3=XY */
static inline Affine2D aff_from_flash(double fx, double fy, int mirror, double rot_deg, double scale) {
    double mx = (mirror == 1 || mirror == 3) ? -1.0 : 1.0;
    double my = (mirror == 2 || mirror == 3) ? -1.0 : 1.0;
    double co = 1.0, si = 0.0;
    if (rot_deg != 0.0) {
        double rad = rot_deg * GF_DEG2RAD;
        co = cos(rad);
        si = sin(rad);
    }
    Affine2D m = {
        scale * co * mx,
        -scale * si * my,
        scale * si * mx,
        scale * co * my,
        fx,
        fy
    };
    return m;
}

static inline void rot_pt(double x, double y, double deg, double *ox, double *oy) {
    if (deg == 0.0) {
        *ox = x;
        *oy = y;
        return;
    }
    double rad = deg * GF_DEG2RAD;
    double co = cos(rad), si = sin(rad);
    *ox = x * co - y * si;
    *oy = x * si + y * co;
}

typedef struct {
    double x, y;
} Pt2D;

typedef struct {
    uint8_t is_arc;
    uint8_t flags; /* ARC_CW | ARC_FULL */
    double x1, y1, x2, y2;
    double cx, cy, r;
} ContourSeg;

typedef struct {
    uint32_t seg_start;
    uint32_t seg_count;
    uint8_t is_poly; /* 1: compact linear polygon in L->pts (16B/pt), 0: ContourSeg in L->segs */
} ContourSpan;

typedef struct {
    uint8_t kind;
    uint8_t pol;   /* 1=dark, 0=clear */
    uint8_t flags; /* ARC_CW | ARC_FULL */
    uint8_t pad;
    uint32_t idx;
    uint32_t count;
    double d0, d1, d2, d3, d4, d5, d6, d7;
} FastOp;

typedef struct {
    int has_bbox;
    double min_x, min_y, max_x, max_y;
    uint32_t op_start;
    uint32_t op_count;
} MaskedMacroEntry;

typedef struct {
    char *key;
    char *val;
} AttrEntry;

typedef struct {
    FastOp *ops;
    uint32_t ops_len, ops_cap;

    Pt2D *pts;
    uint32_t pts_len, pts_cap;

    ContourSeg *segs;
    uint32_t segs_len, segs_cap;

    ContourSpan *contours;
    uint32_t contours_len, contours_cap;

    /* Separate op pool for masked macros */
    FastOp *mops;
    uint32_t mops_len, mops_cap;
    MaskedMacroEntry *mmacros;
    uint32_t mmacros_len, mmacros_cap;

    /* Metadata */
    int has_bbox;
    double min_x, min_y, max_x, max_y;
    int image_polarity; /* 1=POS, 0=NEG */
    int has_clear;
    int is_inch;
    int has_min_trace;
    double min_trace_width_mm;

    double *drill_diams;
    uint32_t drill_diams_len, drill_diams_cap;

    AttrEntry *attrs;
    uint32_t attrs_len, attrs_cap;
} FastLayer;

static inline void fl_init(FastLayer *L, size_t hint_bytes) {
    memset(L, 0, sizeof(*L));
    L->image_polarity = 1;
    uint32_t est_ops = (uint32_t)(hint_bytes / 128) + 64;
    if (est_ops > 65536) est_ops = 65536;
    L->ops_cap = est_ops;
    L->ops = (FastOp *)malloc((size_t)est_ops * sizeof(FastOp));
}

static inline void fl_free(FastLayer *L) {
    free(L->ops);
    free(L->pts);
    free(L->segs);
    free(L->contours);
    free(L->mops);
    free(L->mmacros);
    free(L->drill_diams);
    for (uint32_t i = 0; i < L->attrs_len; i++) {
        free(L->attrs[i].key);
        free(L->attrs[i].val);
    }
    free(L->attrs);
    memset(L, 0, sizeof(*L));
}

static inline void fl_add_attr(FastLayer *L, const char *k, size_t klen, const char *v, size_t vlen) {
    if (L->attrs_len == L->attrs_cap) {
        uint32_t nc = L->attrs_cap ? L->attrs_cap * 2 : 16;
        L->attrs = (AttrEntry *)realloc(L->attrs, (size_t)nc * sizeof(AttrEntry));
        L->attrs_cap = nc;
    }
    char *ks = (char *)malloc(klen + 1);
    char *vs = (char *)malloc(vlen + 1);
    memcpy(ks, k, klen); ks[klen] = '\0';
    memcpy(vs, v, vlen); vs[vlen] = '\0';
    L->attrs[L->attrs_len].key = ks;
    L->attrs[L->attrs_len].val = vs;
    L->attrs_len++;
}

static inline void fl_add_drill_diam(FastLayer *L, double d) {
    if (L->drill_diams_len == L->drill_diams_cap) {
        uint32_t nc = L->drill_diams_cap ? L->drill_diams_cap * 2 : 16;
        L->drill_diams = (double *)realloc(L->drill_diams, (size_t)nc * sizeof(double));
        L->drill_diams_cap = nc;
    }
    L->drill_diams[L->drill_diams_len++] = d;
}

static inline uint32_t fl_push_pts(FastLayer *L, const Pt2D *src, uint32_t n) {
    uint32_t start = L->pts_len;
    if (L->pts_len + n > L->pts_cap) {
        uint32_t nc = L->pts_cap ? L->pts_cap * 2 : 256;
        while (nc < L->pts_len + n) nc *= 2;
        L->pts = (Pt2D *)realloc(L->pts, (size_t)nc * sizeof(Pt2D));
        L->pts_cap = nc;
    }
    memcpy(L->pts + start, src, (size_t)n * sizeof(Pt2D));
    L->pts_len += n;
    return start;
}

static inline uint32_t fl_push_segs(FastLayer *L, const ContourSeg *src, uint32_t n) {
    uint32_t start = L->segs_len;
    if (L->segs_len + n > L->segs_cap) {
        uint32_t nc = L->segs_cap ? L->segs_cap * 2 : 512;
        while (nc < L->segs_len + n) nc *= 2;
        L->segs = (ContourSeg *)realloc(L->segs, (size_t)nc * sizeof(ContourSeg));
        L->segs_cap = nc;
    }
    memcpy(L->segs + start, src, (size_t)n * sizeof(ContourSeg));
    L->segs_len += n;
    return start;
}

static inline uint32_t fl_push_contours(FastLayer *L, const ContourSpan *src, uint32_t n) {
    uint32_t start = L->contours_len;
    if (L->contours_len + n > L->contours_cap) {
        uint32_t nc = L->contours_cap ? L->contours_cap * 2 : 64;
        while (nc < L->contours_len + n) nc *= 2;
        L->contours = (ContourSpan *)realloc(L->contours, (size_t)nc * sizeof(ContourSpan));
        L->contours_cap = nc;
    }
    memcpy(L->contours + start, src, (size_t)n * sizeof(ContourSpan));
    L->contours_len += n;
    return start;
}

static inline void fl_push_op(FastLayer *L, const FastOp *op) {
    if (L->ops_len == L->ops_cap) {
        uint32_t nc = L->ops_cap ? L->ops_cap * 2 : 256;
        L->ops = (FastOp *)realloc(L->ops, (size_t)nc * sizeof(FastOp));
        L->ops_cap = nc;
    }
    if (op->pol == 0) L->has_clear = 1;
    L->ops[L->ops_len++] = *op;
}

/* BBox helpers */
typedef struct {
    int valid;
    double min_x, min_y, max_x, max_y;
} BBox;

static inline void bb_expand(BBox *b, double x0, double y0, double x1, double y1) {
    if (!b->valid) {
        b->valid = 1;
        b->min_x = x0; b->min_y = y0; b->max_x = x1; b->max_y = y1;
    } else {
        if (x0 < b->min_x) b->min_x = x0;
        if (y0 < b->min_y) b->min_y = y0;
        if (x1 > b->max_x) b->max_x = x1;
        if (y1 > b->max_y) b->max_y = y1;
    }
}

static inline void bb_expand_pt(BBox *b, double x, double y) {
    bb_expand(b, x, y, x, y);
}

static inline double pos_mod_2pi(double a) {
    double r = fmod(a, GF_TWO_PI);
    return r < 0.0 ? r + GF_TWO_PI : r;
}

static inline double arc_sweep_c(double x1, double y1, double x2, double y2,
                                 double cx, double cy, int cw, int full) {
    if (full) return GF_TWO_PI;
    double a1 = atan2(y1 - cy, x1 - cx);
    double a2 = atan2(y2 - cy, x2 - cx);
    return cw ? pos_mod_2pi(a1 - a2) : pos_mod_2pi(a2 - a1);
}

static inline int arc_contains_c(double a1, double sweep, int cw, double target) {
    if (sweep >= GF_TWO_PI - 1e-9) return 1;
    double d = cw ? pos_mod_2pi(a1 - target) : pos_mod_2pi(target - a1);
    return d <= sweep + 1e-9;
}

static inline void bb_expand_arc(BBox *b, double x1, double y1, double x2, double y2,
                                 double cx, double cy, double r, int cw, int full, double pad) {
    if (full) {
        bb_expand(b, cx - r - pad, cy - r - pad, cx + r + pad, cy + r + pad);
        return;
    }
    double xlo = x1 < x2 ? x1 : x2;
    double xhi = x1 > x2 ? x1 : x2;
    double ylo = y1 < y2 ? y1 : y2;
    double yhi = y1 > y2 ? y1 : y2;
    if (r > 1e-12) {
        double a1 = atan2(y1 - cy, x1 - cx);
        double sw = arc_sweep_c(x1, y1, x2, y2, cx, cy, cw, 0);
        if (arc_contains_c(a1, sw, cw, 0.0) && cx + r > xhi) xhi = cx + r;
        if (arc_contains_c(a1, sw, cw, GF_HALF_PI) && cy + r > yhi) yhi = cy + r;
        if (arc_contains_c(a1, sw, cw, M_PI) && cx - r < xlo) xlo = cx - r;
        if (arc_contains_c(a1, sw, cw, 1.5 * M_PI) && cy - r < ylo) ylo = cy - r;
    }
    bb_expand(b, xlo - pad, ylo - pad, xhi + pad, yhi + pad);
}

static inline void solve_g75_c(double x1, double y1, double x2, double y2,
                               double iv, double jv,
                               double *ocx, double *ocy, double *orad, int *ofull) {
    double cx = x1 + iv, cy = y1 + jv;
    double r1 = hypot(iv, jv);
    double r2 = hypot(x2 - cx, y2 - cy);
    double dist = hypot(x2 - x1, y2 - y1);
    double r = (r1 > 0.0 && r2 > 0.0) ? 0.5 * (r1 + r2) : (r1 > r2 ? r1 : r2);
    double rmax = r > 1.0 ? r : 1.0;
    int full = (r > 1e-12 && dist <= 1e-6 * rmax);
    if (!full && r < 0.5 * dist) r = 0.5 * dist;
    *ocx = cx; *ocy = cy; *orad = r; *ofull = full;
}

static inline void solve_g74_c(double x1, double y1, double x2, double y2,
                               double iv, double jv, int cw,
                               double *ocx, double *ocy, double *orad, int *ofull) {
    double dist = hypot(x2 - x1, y2 - y1);
    if (dist <= 1e-12) {
        *ocx = x1; *ocy = y1; *orad = 0.0; *ofull = 0;
        return;
    }
    double ai = fabs(iv), aj = fabs(jv);
    int has_best = 0, has_fb = 0;
    double best_score = 1e300, fb_score = 1e300;
    double bcx = x1 + iv, bcy = y1 + jv, br = hypot(iv, jv);
    double fcx = bcx, fcy = bcy, fr = br;
    const double signs[2] = {1.0, -1.0};
    for (int a = 0; a < 2; a++) {
        for (int b = 0; b < 2; b++) {
            double cx = x1 + signs[a] * ai;
            double cy = y1 + signs[b] * aj;
            double r1 = hypot(x1 - cx, y1 - cy);
            double r2 = hypot(x2 - cx, y2 - cy);
            if (r1 <= 1e-12 && r2 <= 1e-12) continue;
            double a1 = atan2(y1 - cy, x1 - cx);
            double a2 = atan2(y2 - cy, x2 - cx);
            double sw = cw ? pos_mod_2pi(a1 - a2) : pos_mod_2pi(a2 - a1);
            double err = fabs(r1 - r2);
            double r = 0.5 * (r1 + r2);
            if (sw > 1e-9 && sw <= GF_HALF_PI + 1e-3) {
                if (err < best_score) {
                    best_score = err;
                    bcx = cx; bcy = cy; br = r; has_best = 1;
                }
            }
            double fsc = err + 0.01 * sw;
            if (fsc < fb_score) {
                fb_score = fsc;
                fcx = cx; fcy = cy; fr = r; has_fb = 1;
            }
        }
    }
    if (has_best) { *ocx = bcx; *ocy = bcy; *orad = br; *ofull = 0; }
    else if (has_fb) { *ocx = fcx; *ocy = fcy; *orad = fr; *ofull = 0; }
    else { *ocx = x1 + iv; *ocy = y1 + jv; *orad = hypot(iv, jv); *ofull = 0; }
}

static inline void op_expand_bbox(const FastLayer *L, const FastOp *op, BBox *b) {
    switch (op->kind) {
        case OP_LINE: {
            double r = 0.5 * op->d4;
            double x0 = op->d0 < op->d2 ? op->d0 : op->d2;
            double x1 = op->d0 > op->d2 ? op->d0 : op->d2;
            double y0 = op->d1 < op->d3 ? op->d1 : op->d3;
            double y1 = op->d1 > op->d3 ? op->d1 : op->d3;
            bb_expand(b, x0 - r, y0 - r, x1 + r, y1 + r);
            break;
        }
        case OP_ARC:
            bb_expand_arc(b, op->d0, op->d1, op->d2, op->d3, op->d4, op->d5,
                          op->d6, (op->flags & ARC_CW) != 0, (op->flags & ARC_FULL) != 0,
                          0.5 * op->d7);
            break;
        case OP_CIRCLE: {
            double r = 0.5 * op->d2;
            bb_expand(b, op->d0 - r, op->d1 - r, op->d0 + r, op->d1 + r);
            break;
        }
        case OP_RECT: {
            double hw = 0.5 * op->d2, hh = 0.5 * op->d3, rot = op->d6;
            if (rot == 0.0) {
                bb_expand(b, op->d0 - hw, op->d1 - hh, op->d0 + hw, op->d1 + hh);
            } else {
                double rad = rot * GF_DEG2RAD;
                double co = fabs(cos(rad)), si = fabs(sin(rad));
                double ex = hw * co + hh * si, ey = hw * si + hh * co;
                bb_expand(b, op->d0 - ex, op->d1 - ey, op->d0 + ex, op->d1 + ey);
            }
            break;
        }
        case OP_OBROUND: {
            double w = op->d2, h = op->d3, hw = 0.5 * w, hh = 0.5 * h, rot = op->d6;
            if (rot == 0.0) {
                bb_expand(b, op->d0 - hw, op->d1 - hh, op->d0 + hw, op->d1 + hh);
            } else {
                double rad = rot * GF_DEG2RAD;
                double co = cos(rad), si = sin(rad);
                double r, hs, dx, dy;
                if (w >= h) {
                    r = hh; hs = hw - r;
                    dx = fabs(hs * co); dy = fabs(hs * si);
                } else {
                    r = hw; hs = hh - r;
                    dx = fabs(hs * si); dy = fabs(hs * co);
                }
                bb_expand(b, op->d0 - dx - r, op->d1 - dy - r, op->d0 + dx + r, op->d1 + dy + r);
            }
            break;
        }
        case OP_POLY: {
            double r = 0.5 * op->d2, base = op->d3 * GF_DEG2RAD;
            uint32_t n = op->count;
            double step = GF_TWO_PI / (double)n;
            for (uint32_t k = 0; k < n; k++) {
                double ang = base + k * step;
                bb_expand_pt(b, op->d0 + r * cos(ang), op->d1 + r * sin(ang));
            }
            break;
        }
        case OP_POLYGON: {
            const Pt2D *pts = L->pts + op->idx;
            for (uint32_t k = 0; k < op->count; k++) {
                bb_expand_pt(b, pts[k].x, pts[k].y);
            }
            break;
        }
        case OP_REGION: {
            const ContourSpan *cs = L->contours + op->idx;
            for (uint32_t ci = 0; ci < op->count; ci++) {
                if (cs[ci].is_poly) {
                    const Pt2D *pts = L->pts + cs[ci].seg_start;
                    uint32_t pc = cs[ci].seg_count;
                    for (uint32_t k = 0; k < pc; k++) {
                        bb_expand_pt(b, pts[k].x, pts[k].y);
                    }
                } else {
                    const ContourSeg *segs = L->segs + cs[ci].seg_start;
                    for (uint32_t si = 0; si < cs[ci].seg_count; si++) {
                        const ContourSeg *sg = &segs[si];
                        if (!sg->is_arc) {
                            double x0 = sg->x1 < sg->x2 ? sg->x1 : sg->x2;
                            double x1 = sg->x1 > sg->x2 ? sg->x1 : sg->x2;
                            double y0 = sg->y1 < sg->y2 ? sg->y1 : sg->y2;
                            double y1 = sg->y1 > sg->y2 ? sg->y1 : sg->y2;
                            bb_expand(b, x0, y0, x1, y1);
                        } else {
                            bb_expand_arc(b, sg->x1, sg->y1, sg->x2, sg->y2,
                                          sg->cx, sg->cy, sg->r,
                                          (sg->flags & ARC_CW) != 0, (sg->flags & ARC_FULL) != 0, 0.0);
                        }
                    }
                }
            }
            break;
        }
        case OP_MACRO_MASKED: {
            if (op->idx < L->mmacros_len) {
                const MaskedMacroEntry *me = &L->mmacros[op->idx];
                if (me->has_bbox) {
                    double fx = op->d0, fy = op->d1;
                    double a = op->d2, bm = op->d3, c = op->d4, d = op->d5;
                    double xs[4] = {me->min_x, me->max_x, me->max_x, me->min_x};
                    double ys[4] = {me->min_y, me->min_y, me->max_y, me->max_y};
                    for (int k = 0; k < 4; k++) {
                        bb_expand_pt(b, a * xs[k] + bm * ys[k] + fx, c * xs[k] + d * ys[k] + fy);
                    }
                }
            }
            break;
        }
    }
}

static inline void fl_compute_bbox(FastLayer *L) {
    BBox b = {0, 0, 0, 0, 0};
    for (uint32_t i = 0; i < L->ops_len; i++) {
        op_expand_bbox(L, &L->ops[i], &b);
    }
    L->has_bbox = b.valid;
    L->min_x = b.min_x; L->min_y = b.min_y;
    L->max_x = b.max_x; L->max_y = b.max_y;
}

/* Transform a single FastOp in place or appending new pts/segs into L */
static inline FastOp transform_fast_op(FastLayer *L, const FastOp *src, const Affine2D *m, int inv_pol) {
    FastOp op = *src;
    if (inv_pol) op.pol = 1 - op.pol;
    if (aff_is_identity(m)) return op;

    double uscale = 1.0;
    bool is_uniform = aff_uniform_scale(m, &uscale);
    int flips = aff_det(m) < 0.0;
    double rot_add = atan2(m->c, m->a) * GF_RAD2DEG;

    switch (op.kind) {
        case OP_LINE: {
            double x1 = op.d0, y1 = op.d1, x2 = op.d2, y2 = op.d3;
            op.d0 = m->a * x1 + m->b * y1 + m->e;
            op.d1 = m->c * x1 + m->d * y1 + m->f;
            op.d2 = m->a * x2 + m->b * y2 + m->e;
            op.d3 = m->c * x2 + m->d * y2 + m->f;
            if (is_uniform) {
                op.d4 *= uscale;
            } else {
                op.d4 *= 0.5 * (hypot(m->a, m->c) + hypot(m->b, m->d));
            }
            break;
        }
        case OP_ARC: {
            double x1 = op.d0, y1 = op.d1, x2 = op.d2, y2 = op.d3, cx = op.d4, cy = op.d5;
            op.d0 = m->a * x1 + m->b * y1 + m->e;
            op.d1 = m->c * x1 + m->d * y1 + m->f;
            op.d2 = m->a * x2 + m->b * y2 + m->e;
            op.d3 = m->c * x2 + m->d * y2 + m->f;
            op.d4 = m->a * cx + m->b * cy + m->e;
            op.d5 = m->c * cx + m->d * cy + m->f;
            if (flips) op.flags ^= ARC_CW;
            if (is_uniform) {
                op.d6 *= uscale;
                op.d7 *= uscale;
            } else {
                op.d6 *= hypot(m->a, m->c);
            }
            break;
        }
        case OP_CIRCLE: {
            double x = op.d0, y = op.d1;
            double nx = m->a * x + m->b * y + m->e;
            double ny = m->c * x + m->d * y + m->f;
            if (is_uniform) {
                op.d0 = nx; op.d1 = ny;
                op.d2 *= uscale; op.d3 *= uscale; op.d4 *= uscale;
                if (op.d4 > 0.0) {
                    double nr = (flips ? -op.d5 : op.d5) + rot_add;
                    op.d5 = fmod(nr, 360.0);
                } else {
                    op.d5 = 0.0;
                }
            } else {
                Pt2D pts[48];
                double r = 0.5 * op.d2;
                for (int k = 0; k < 48; k++) {
                    double ang = GF_TWO_PI * k / 48.0;
                    double px = x + r * cos(ang), py = y + r * sin(ang);
                    pts[k].x = m->a * px + m->b * py + m->e;
                    pts[k].y = m->c * px + m->d * py + m->f;
                }
                op.kind = OP_POLYGON;
                op.idx = fl_push_pts(L, pts, 48);
                op.count = 48;
                op.d0 = nx; op.d1 = ny; op.d2 = src->d3; op.d3 = src->d4; op.d4 = 0.0;
            }
            break;
        }
        case OP_RECT: {
            double x = op.d0, y = op.d1;
            double nx = m->a * x + m->b * y + m->e;
            double ny = m->c * x + m->d * y + m->f;
            if (is_uniform) {
                op.d0 = nx; op.d1 = ny;
                op.d2 *= uscale; op.d3 *= uscale; op.d4 *= uscale; op.d5 *= uscale;
                op.d6 = fmod((flips ? -op.d6 : op.d6) + rot_add, 360.0);
            } else {
                double rad = op.d6 * GF_DEG2RAD, co = cos(rad), si = sin(rad);
                double hw = 0.5 * op.d2, hh = 0.5 * op.d3;
                double cu[4] = {-hw, hw, hw, -hw}, cv[4] = {-hh, -hh, hh, hh};
                Pt2D pts[4];
                for (int k = 0; k < 4; k++) {
                    double px = x + cu[k] * co - cv[k] * si;
                    double py = y + cu[k] * si + cv[k] * co;
                    pts[k].x = m->a * px + m->b * py + m->e;
                    pts[k].y = m->c * px + m->d * py + m->f;
                }
                op.kind = OP_POLYGON;
                op.idx = fl_push_pts(L, pts, 4);
                op.count = 4;
                op.d0 = nx; op.d1 = ny; op.d2 = src->d4; op.d3 = src->d5; op.d4 = 0.0;
            }
            break;
        }
        case OP_OBROUND: {
            double x = op.d0, y = op.d1;
            double nx = m->a * x + m->b * y + m->e;
            double ny = m->c * x + m->d * y + m->f;
            if (is_uniform) {
                op.d0 = nx; op.d1 = ny;
                op.d2 *= uscale; op.d3 *= uscale; op.d4 *= uscale; op.d5 *= uscale;
                op.d6 = fmod((flips ? -op.d6 : op.d6) + rot_add, 360.0);
            } else {
                double rad = op.d6 * GF_DEG2RAD, co = cos(rad), si = sin(rad);
                double w = op.d2, h = op.d3;
                Pt2D pts[34];
                int n = 0;
                if (w >= h) {
                    double r = 0.5 * h, sp = 0.5 * (w - h);
                    for (int k = 0; k <= 16; k++) {
                        double ang = -GF_HALF_PI + M_PI * k / 16.0;
                        double u = sp + r * cos(ang), v = r * sin(ang);
                        double px = x + u * co - v * si, py = y + u * si + v * co;
                        pts[n].x = m->a * px + m->b * py + m->e;
                        pts[n].y = m->c * px + m->d * py + m->f; n++;
                    }
                    for (int k = 0; k <= 16; k++) {
                        double ang = GF_HALF_PI + M_PI * k / 16.0;
                        double u = -sp + r * cos(ang), v = r * sin(ang);
                        double px = x + u * co - v * si, py = y + u * si + v * co;
                        pts[n].x = m->a * px + m->b * py + m->e;
                        pts[n].y = m->c * px + m->d * py + m->f; n++;
                    }
                } else {
                    double r = 0.5 * w, sp = 0.5 * (h - w);
                    for (int k = 0; k <= 16; k++) {
                        double ang = M_PI * k / 16.0;
                        double u = r * cos(ang), v = sp + r * sin(ang);
                        double px = x + u * co - v * si, py = y + u * si + v * co;
                        pts[n].x = m->a * px + m->b * py + m->e;
                        pts[n].y = m->c * px + m->d * py + m->f; n++;
                    }
                    for (int k = 0; k <= 16; k++) {
                        double ang = M_PI + M_PI * k / 16.0;
                        double u = r * cos(ang), v = -sp + r * sin(ang);
                        double px = x + u * co - v * si, py = y + u * si + v * co;
                        pts[n].x = m->a * px + m->b * py + m->e;
                        pts[n].y = m->c * px + m->d * py + m->f; n++;
                    }
                }
                op.kind = OP_POLYGON;
                op.idx = fl_push_pts(L, pts, (uint32_t)n);
                op.count = (uint32_t)n;
                op.d0 = nx; op.d1 = ny; op.d2 = src->d4; op.d3 = src->d5; op.d4 = 0.0;
            }
            break;
        }
        case OP_POLY: {
            double x = op.d0, y = op.d1;
            double nx = m->a * x + m->b * y + m->e;
            double ny = m->c * x + m->d * y + m->f;
            if (is_uniform && !flips) {
                op.d0 = nx; op.d1 = ny;
                op.d2 *= uscale;
                op.d3 = fmod(op.d3 + rot_add, 360.0);
                op.d4 *= uscale; op.d5 *= uscale;
            } else {
                uint32_t nv = op.count;
                Pt2D *pts = (Pt2D *)malloc((size_t)nv * sizeof(Pt2D));
                double r = 0.5 * op.d2, base = op.d3 * GF_DEG2RAD, step = GF_TWO_PI / (double)nv;
                for (uint32_t k = 0; k < nv; k++) {
                    double ang = base + k * step;
                    double px = x + r * cos(ang), py = y + r * sin(ang);
                    pts[k].x = m->a * px + m->b * py + m->e;
                    pts[k].y = m->c * px + m->d * py + m->f;
                }
                double sc = is_uniform ? uscale : 1.0;
                double nrot = fmod((flips ? -op.d3 : op.d3) + rot_add, 360.0);
                op.kind = OP_POLYGON;
                op.idx = fl_push_pts(L, pts, nv);
                op.count = nv;
                op.d0 = nx; op.d1 = ny; op.d2 = src->d4 * sc; op.d3 = src->d5 * sc; op.d4 = nrot;
                free(pts);
            }
            break;
        }
        case OP_POLYGON: {
            uint32_t n = op.count;
            Pt2D *tmp = (Pt2D *)malloc((size_t)n * sizeof(Pt2D));
            const Pt2D *spts = L->pts + op.idx;
            for (uint32_t k = 0; k < n; k++) {
                tmp[k].x = m->a * spts[k].x + m->b * spts[k].y + m->e;
                tmp[k].y = m->c * spts[k].x + m->d * spts[k].y + m->f;
            }
            op.idx = fl_push_pts(L, tmp, n);
            free(tmp);
            if (op.d2 > 0.0) {
                double hx = op.d0, hy = op.d1;
                op.d0 = m->a * hx + m->b * hy + m->e;
                op.d1 = m->c * hx + m->d * hy + m->f;
                double sc = is_uniform ? uscale : 1.0;
                op.d2 *= sc; op.d3 *= sc;
                op.d4 = fmod((flips ? -op.d4 : op.d4) + rot_add, 360.0);
            }
            break;
        }
        case OP_REGION: {
            uint32_t nc = op.count;
            ContourSpan *new_cs = (ContourSpan *)malloc((size_t)nc * sizeof(ContourSpan));
            uint32_t orig_c_start = op.idx;
            for (uint32_t ci = 0; ci < nc; ci++) {
                uint32_t ss = L->contours[orig_c_start + ci].seg_start;
                uint32_t sc = L->contours[orig_c_start + ci].seg_count;
                if (L->contours[orig_c_start + ci].is_poly) {
                    if (L->pts_len + sc > L->pts_cap) {
                        uint32_t cap = L->pts_cap ? L->pts_cap * 2 : 256;
                        while (cap < L->pts_len + sc) cap *= 2;
                        L->pts = (Pt2D *)realloc(L->pts, (size_t)cap * sizeof(Pt2D));
                        L->pts_cap = cap;
                    }
                    uint32_t out_p_start = L->pts_len;
                    for (uint32_t k = 0; k < sc; k++) {
                        double px = L->pts[ss + k].x, py = L->pts[ss + k].y;
                        L->pts[out_p_start + k].x = m->a * px + m->b * py + m->e;
                        L->pts[out_p_start + k].y = m->c * px + m->d * py + m->f;
                    }
                    L->pts_len += sc;
                    new_cs[ci].seg_start = out_p_start;
                    new_cs[ci].seg_count = sc;
                    new_cs[ci].is_poly = 1;
                    continue;
                }
                uint32_t out_s_start = L->segs_len;
                for (uint32_t si = 0; si < sc; si++) {
                    ContourSeg sg = L->segs[ss + si];
                    if (!sg.is_arc) {
                        ContourSeg nsg;
                        nsg.is_arc = 0; nsg.flags = 0;
                        nsg.x1 = m->a * sg.x1 + m->b * sg.y1 + m->e;
                        nsg.y1 = m->c * sg.x1 + m->d * sg.y1 + m->f;
                        nsg.x2 = m->a * sg.x2 + m->b * sg.y2 + m->e;
                        nsg.y2 = m->c * sg.x2 + m->d * sg.y2 + m->f;
                        nsg.cx = nsg.cy = nsg.r = 0.0;
                        fl_push_segs(L, &nsg, 1);
                    } else if (is_uniform) {
                        ContourSeg nsg;
                        nsg.is_arc = 1;
                        nsg.flags = flips ? (sg.flags ^ ARC_CW) : sg.flags;
                        nsg.x1 = m->a * sg.x1 + m->b * sg.y1 + m->e;
                        nsg.y1 = m->c * sg.x1 + m->d * sg.y1 + m->f;
                        nsg.x2 = m->a * sg.x2 + m->b * sg.y2 + m->e;
                        nsg.y2 = m->c * sg.x2 + m->d * sg.y2 + m->f;
                        nsg.cx = m->a * sg.cx + m->b * sg.cy + m->e;
                        nsg.cy = m->c * sg.cx + m->d * sg.cy + m->f;
                        nsg.r = sg.r * uscale;
                        fl_push_segs(L, &nsg, 1);
                    } else {
                        /* Non-uniform scale: discretize arc into polyline */
                        int cw = (sg.flags & ARC_CW) != 0;
                        int full = (sg.flags & ARC_FULL) != 0;
                        double a1 = atan2(sg.y1 - sg.cy, sg.x1 - sg.cx);
                        double sw = arc_sweep_c(sg.x1, sg.y1, sg.x2, sg.y2, sg.cx, sg.cy, cw, full);
                        int steps = (int)ceil(sw / (M_PI / 36.0));
                        if (steps < 8) steps = 8;
                        double px = m->a * sg.x1 + m->b * sg.y1 + m->e;
                        double py = m->c * sg.x1 + m->d * sg.y1 + m->f;
                        for (int k = 1; k <= steps; k++) {
                            double ang = cw ? (a1 - sw * k / steps) : (a1 + sw * k / steps);
                            double ux = sg.cx + sg.r * cos(ang), uy = sg.cy + sg.r * sin(ang);
                            double qx = m->a * ux + m->b * uy + m->e;
                            double qy = m->c * ux + m->d * uy + m->f;
                            ContourSeg nsg = {0, 0, px, py, qx, qy, 0, 0, 0};
                            fl_push_segs(L, &nsg, 1);
                            px = qx; py = qy;
                        }
                    }
                }
                new_cs[ci].seg_start = out_s_start;
                new_cs[ci].seg_count = L->segs_len - out_s_start;
                new_cs[ci].is_poly = 0;
            }
            op.idx = fl_push_contours(L, new_cs, nc);
            free(new_cs);
            break;
        }
        case OP_MACRO_MASKED: {
            Affine2D inner = {op.d2, op.d3, op.d4, op.d5, op.d0, op.d1};
            Affine2D comp = aff_compose(m, &inner);
            op.d0 = comp.e; op.d1 = comp.f;
            op.d2 = comp.a; op.d3 = comp.b;
            op.d4 = comp.c; op.d5 = comp.d;
            break;
        }
    }
    return op;
}

/* Minkowski sum polygon for rectangular linear draw */
static inline int rect_stroke_pts_c(double x1, double y1, double x2, double y2,
                                    double w, double h, Pt2D out[6]) {
    double hw = 0.5 * w, hh = 0.5 * h;
    double dx = x2 - x1, dy = y2 - y1;
    if (fabs(dx) < GF_EPS && fabs(dy) < GF_EPS) {
        out[0] = (Pt2D){x1 - hw, y1 - hh}; out[1] = (Pt2D){x1 + hw, y1 - hh};
        out[2] = (Pt2D){x1 + hw, y1 + hh}; out[3] = (Pt2D){x1 - hw, y1 + hh};
        return 4;
    }
    if (fabs(dx) < GF_EPS) {
        double ylo = (y1 < y2 ? y1 : y2) - hh, yhi = (y1 > y2 ? y1 : y2) + hh;
        out[0] = (Pt2D){x1 - hw, ylo}; out[1] = (Pt2D){x1 + hw, ylo};
        out[2] = (Pt2D){x1 + hw, yhi}; out[3] = (Pt2D){x1 - hw, yhi};
        return 4;
    }
    if (fabs(dy) < GF_EPS) {
        double xlo = (x1 < x2 ? x1 : x2) - hw, xhi = (x1 > x2 ? x1 : x2) + hw;
        out[0] = (Pt2D){xlo, y1 - hh}; out[1] = (Pt2D){xhi, y1 - hh};
        out[2] = (Pt2D){xhi, y1 + hh}; out[3] = (Pt2D){xlo, y1 + hh};
        return 4;
    }
    if (dx < 0.0) {
        double tx = x1, ty = y1; x1 = x2; y1 = y2; x2 = tx; y2 = ty; dy = -dy;
    }
    if (dy > 0.0) {
        out[0] = (Pt2D){x1 - hw, y1 - hh}; out[1] = (Pt2D){x1 + hw, y1 - hh};
        out[2] = (Pt2D){x2 + hw, y2 - hh}; out[3] = (Pt2D){x2 + hw, y2 + hh};
        out[4] = (Pt2D){x2 - hw, y2 + hh}; out[5] = (Pt2D){x1 - hw, y1 + hh};
        return 6;
    }
    out[0] = (Pt2D){x1 - hw, y1 - hh}; out[1] = (Pt2D){x2 - hw, y2 - hh};
    out[2] = (Pt2D){x2 + hw, y2 - hh}; out[3] = (Pt2D){x2 + hw, y2 + hh};
    out[4] = (Pt2D){x1 + hw, y1 + hh}; out[5] = (Pt2D){x1 - hw, y1 + hh};
    return 6;
}

/* Minkowski sum contour for obround linear draw */
static inline int obround_stroke_segs_c(double x1, double y1, double x2, double y2,
                                        double w, double h, ContourSeg out[8]) {
    double r = 0.5 * (w < h ? w : h);
    double s = 0.5 * fabs(w - h);
    Pt2D pts[4];
    if (w >= h) {
        pts[0] = (Pt2D){x1 - s, y1}; pts[1] = (Pt2D){x1 + s, y1};
        pts[2] = (Pt2D){x2 - s, y2}; pts[3] = (Pt2D){x2 + s, y2};
    } else {
        pts[0] = (Pt2D){x1, y1 - s}; pts[1] = (Pt2D){x1, y1 + s};
        pts[2] = (Pt2D){x2, y2 - s}; pts[3] = (Pt2D){x2, y2 + s};
    }
    /* Sort 4 points lexicographically (insertion sort) */
    for (int i = 1; i < 4; i++) {
        Pt2D key = pts[i];
        int j = i - 1;
        while (j >= 0 && (pts[j].x > key.x || (pts[j].x == key.x && pts[j].y > key.y))) {
            pts[j + 1] = pts[j]; j--;
        }
        pts[j + 1] = key;
    }
    /* Dedup */
    Pt2D u[4]; int nu = 0;
    for (int i = 0; i < 4; i++) {
        if (nu == 0 || fabs(pts[i].x - u[nu - 1].x) > GF_EPS || fabs(pts[i].y - u[nu - 1].y) > GF_EPS)
            u[nu++] = pts[i];
    }
    if (nu < 2) return 0;
    Pt2D lower[4], upper[4]; int nl = 0, nup = 0;
    for (int i = 0; i < nu; i++) {
        while (nl >= 2 && (lower[nl - 1].x - lower[nl - 2].x) * (u[i].y - lower[nl - 2].y) -
                          (lower[nl - 1].y - lower[nl - 2].y) * (u[i].x - lower[nl - 2].x) <= GF_EPS)
            nl--;
        lower[nl++] = u[i];
    }
    for (int i = nu - 1; i >= 0; i--) {
        while (nup >= 2 && (upper[nup - 1].x - upper[nup - 2].x) * (u[i].y - upper[nup - 2].y) -
                           (upper[nup - 1].y - upper[nup - 2].y) * (u[i].x - upper[nup - 2].x) <= GF_EPS)
            nup--;
        upper[nup++] = u[i];
    }
    Pt2D hull[4]; int nh = 0;
    for (int i = 0; i < nl - 1; i++) hull[nh++] = lower[i];
    for (int i = 0; i < nup - 1; i++) hull[nh++] = upper[i];
    if (nh < 2) return 0;

    typedef struct { double sx, sy, ex, ey, cx, cy; } OEdge;
    OEdge edges[4]; int ne = 0;
    for (int i = 0; i < nh; i++) {
        Pt2D a = hull[i], b = hull[(i + 1) % nh];
        double ex = b.x - a.x, ey = b.y - a.y, el = hypot(ex, ey);
        if (el <= GF_EPS) continue;
        double nx = (ey / el) * r, ny = (-ex / el) * r;
        edges[ne++] = (OEdge){a.x + nx, a.y + ny, b.x + nx, b.y + ny, b.x, b.y};
    }
    int nout = 0;
    for (int i = 0; i < ne; i++) {
        OEdge *e = &edges[i], *nxt = &edges[(i + 1) % ne];
        out[nout++] = (ContourSeg){0, 0, e->sx, e->sy, e->ex, e->ey, 0, 0, 0};
        out[nout++] = (ContourSeg){1, 0, e->ex, e->ey, nxt->sx, nxt->sy, e->cx, e->cy, r};
    }
    return nout;
}

/* ==================== APERTURE MACRO EXPRESSION EVALUATOR ==================== */

typedef struct {
    double vals[128];
    int max_id;
} MacroEnv;

static inline double env_get(const MacroEnv *env, int id) {
    return (id >= 1 && id < 128) ? env->vals[id] : 0.0;
}

static inline void env_set(MacroEnv *env, int id, double v) {
    if (id >= 1 && id < 128) {
        env->vals[id] = v;
        if (id > env->max_id) env->max_id = id;
    }
}

typedef struct {
    const char *p;
    const char *end;
    const MacroEnv *env;
} ExprParser;

static inline void ep_skip(ExprParser *ep) {
    while (ep->p < ep->end && (*ep->p == ' ' || *ep->p == '\t' || *ep->p == '\r' || *ep->p == '\n'))
        ep->p++;
}

static double ep_parse_add(ExprParser *ep);

static double ep_parse_primary(ExprParser *ep) {
    ep_skip(ep);
    if (ep->p >= ep->end) return 0.0;
    char c = *ep->p;
    if (c == '(') {
        ep->p++;
        double v = ep_parse_add(ep);
        ep_skip(ep);
        if (ep->p < ep->end && *ep->p == ')') ep->p++;
        return v;
    }
    if (c == '$') {
        ep->p++;
        int id = 0;
        while (ep->p < ep->end && (unsigned)(*ep->p - '0') < 10u) {
            id = id * 10 + (*ep->p - '0');
            ep->p++;
        }
        return env_get(ep->env, id);
    }
    if ((unsigned)(c - '0') < 10u || c == '.') {
        /* Parse unsigned decimal strictly (do NOT treat 0X as hex!) */
        double val = 0.0;
        while (ep->p < ep->end && (unsigned)(*ep->p - '0') < 10u) {
            val = val * 10.0 + (*ep->p - '0');
            ep->p++;
        }
        if (ep->p < ep->end && *ep->p == '.') {
            ep->p++;
            double frac = 0.1;
            while (ep->p < ep->end && (unsigned)(*ep->p - '0') < 10u) {
                val += (*ep->p - '0') * frac;
                frac *= 0.1;
                ep->p++;
            }
        }
        return val;
    }
    ep->p++;
    return 0.0;
}

static double ep_parse_unary(ExprParser *ep) {
    ep_skip(ep);
    if (ep->p < ep->end && (*ep->p == '+' || *ep->p == '-')) {
        char op = *ep->p++;
        double v = ep_parse_unary(ep);
        return op == '-' ? -v : v;
    }
    return ep_parse_primary(ep);
}

static double ep_parse_mul(ExprParser *ep) {
    double v = ep_parse_unary(ep);
    for (;;) {
        ep_skip(ep);
        if (ep->p >= ep->end) break;
        char c = *ep->p;
        if (c == 'x' || c == 'X' || c == '*' || c == '/') {
            ep->p++;
            double rhs = ep_parse_unary(ep);
            if (c == '/') v = (rhs != 0.0) ? (v / rhs) : 0.0;
            else v *= rhs;
        } else {
            break;
        }
    }
    return v;
}

static double ep_parse_add(ExprParser *ep) {
    double v = ep_parse_mul(ep);
    for (;;) {
        ep_skip(ep);
        if (ep->p >= ep->end) break;
        char c = *ep->p;
        if (c == '+' || c == '-') {
            ep->p++;
            double rhs = ep_parse_mul(ep);
            v = (c == '+') ? (v + rhs) : (v - rhs);
        } else {
            break;
        }
    }
    return v;
}

static inline double eval_macro_expr_c(const char *s, const char *end, const MacroEnv *env) {
    ExprParser ep = {s, end, env};
    return ep_parse_add(&ep);
}

/* Evaluate %AM macro body into FastOp list (stored in caller buffer + pts/segs in L) */
static inline void eval_macro_body_c(
    FastLayer *L,
    const char *body, size_t body_len,
    const double *params, int nparams,
    double unit_scale,
    FastOp **out_ops, uint32_t *out_len,
    BBox *out_bb, int *out_has_clear
) {
    MacroEnv env;
    memset(&env, 0, sizeof(env));
    for (int i = 0; i < nparams && i < 127; i++) env.vals[i + 1] = params[i];

    uint32_t cap = 16, len = 0;
    FastOp *ops = (FastOp *)malloc((size_t)cap * sizeof(FastOp));
    int has_clear = 0;
    double s = unit_scale;

    const char *p = body, *end = body + body_len;
    while (p < end) {
        const char *star = (const char *)memchr(p, '*', (size_t)(end - p));
        const char *se = star ? star : end;
        /* trim whitespace */
        const char *a = p, *b = se;
        while (a < b && (*a == ' ' || *a == '\t' || *a == '\r' || *a == '\n')) a++;
        while (b > a && (b[-1] == ' ' || b[-1] == '\t' || b[-1] == '\r' || b[-1] == '\n')) b--;
        p = star ? (star + 1) : end;
        if (a >= b) continue;

        /* Comment 0 ... */
        if (*a == '0' && (a + 1 == b || a[1] == ' ' || a[1] == '\t')) continue;

        /* Variable assignment $n=expr */
        if (*a == '$') {
            const char *eq = (const char *)memchr(a, '=', (size_t)(b - a));
            if (eq) {
                int vid = 0;
                const char *q = a + 1;
                while (q < eq && (unsigned)(*q - '0') < 10u) {
                    vid = vid * 10 + (*q - '0'); q++;
                }
                env_set(&env, vid, eval_macro_expr_c(eq + 1, b, &env));
            }
            continue;
        }

        /* Split comma-separated fields */
        double vals[512];
        int nvals = 0;
        const char *q = a;
        while (q < b && nvals < 512) {
            const char *cm = (const char *)memchr(q, ',', (size_t)(b - q));
            const char *ce = cm ? cm : b;
            /* check non-empty */
            const char *ta = q, *tb = ce;
            while (ta < tb && (*ta == ' ' || *ta == '\t' || *ta == '\r' || *ta == '\n')) ta++;
            while (tb > ta && (tb[-1] == ' ' || tb[-1] == '\t' || tb[-1] == '\r' || tb[-1] == '\n')) tb--;
            if (ta < tb) {
                vals[nvals++] = eval_macro_expr_c(ta, tb, &env);
            }
            q = cm ? (cm + 1) : b;
        }
        if (nvals < 1) continue;
        int code = (int)llround(vals[0]);
        if (code == 0) continue;

        #define PUSH_MOP(OPVAL) do { \
            if (len == cap) { cap *= 2; ops = (FastOp *)realloc(ops, (size_t)cap * sizeof(FastOp)); } \
            ops[len++] = (OPVAL); \
        } while (0)

        if (code == 1 && nvals >= 5) {
            uint8_t exp = ((int)llround(vals[1]) != 0) ? 1 : 0;
            double diam = vals[2] * s, cx = vals[3] * s, cy = vals[4] * s;
            double rot = (nvals >= 6) ? vals[5] : 0.0;
            if (diam >= 0.0) {
                double rcx, rcy; rot_pt(cx, cy, rot, &rcx, &rcy);
                if (!exp) has_clear = 1;
                FastOp op = {OP_CIRCLE, exp, 0, 0, 0, 0, rcx, rcy, diam, 0, 0, 0, 0, 0};
                PUSH_MOP(op);
            }
        } else if ((code == 2 || code == 20) && nvals >= 7) {
            uint8_t exp = ((int)llround(vals[1]) != 0) ? 1 : 0;
            double w = vals[2] * s;
            double x1 = vals[3] * s, y1 = vals[4] * s, x2 = vals[5] * s, y2 = vals[6] * s;
            double rot = (nvals >= 8) ? vals[7] : 0.0;
            double dx = x2 - x1, dy = y2 - y1, dlen = hypot(dx, dy);
            if (w > GF_EPS && dlen > GF_EPS) {
                double nx = (-dy / dlen) * (0.5 * w), ny = (dx / dlen) * (0.5 * w);
                Pt2D c[4];
                rot_pt(x1 - nx, y1 - ny, rot, &c[0].x, &c[0].y);
                rot_pt(x2 - nx, y2 - ny, rot, &c[1].x, &c[1].y);
                rot_pt(x2 + nx, y2 + ny, rot, &c[2].x, &c[2].y);
                rot_pt(x1 + nx, y1 + ny, rot, &c[3].x, &c[3].y);
                if (!exp) has_clear = 1;
                uint32_t pi = fl_push_pts(L, c, 4);
                FastOp op = {OP_POLYGON, exp, 0, 0, pi, 4, 0, 0, 0, 0, 0, 0, 0, 0};
                PUSH_MOP(op);
            }
        } else if (code == 21 && nvals >= 6) {
            uint8_t exp = ((int)llround(vals[1]) != 0) ? 1 : 0;
            double w = vals[2] * s, h = vals[3] * s, cx = vals[4] * s, cy = vals[5] * s;
            double rot = (nvals >= 7) ? vals[6] : 0.0;
            if (w > GF_EPS && h > GF_EPS) {
                double hw = 0.5 * w, hh = 0.5 * h;
                Pt2D c[4];
                rot_pt(cx - hw, cy - hh, rot, &c[0].x, &c[0].y);
                rot_pt(cx + hw, cy - hh, rot, &c[1].x, &c[1].y);
                rot_pt(cx + hw, cy + hh, rot, &c[2].x, &c[2].y);
                rot_pt(cx - hw, cy + hh, rot, &c[3].x, &c[3].y);
                if (!exp) has_clear = 1;
                uint32_t pi = fl_push_pts(L, c, 4);
                FastOp op = {OP_POLYGON, exp, 0, 0, pi, 4, 0, 0, 0, 0, 0, 0, 0, 0};
                PUSH_MOP(op);
            }
        } else if (code == 22 && nvals >= 6) {
            uint8_t exp = ((int)llround(vals[1]) != 0) ? 1 : 0;
            double w = vals[2] * s, h = vals[3] * s, lx = vals[4] * s, ly = vals[5] * s;
            double rot = (nvals >= 7) ? vals[6] : 0.0;
            if (w > GF_EPS && h > GF_EPS) {
                Pt2D c[4];
                rot_pt(lx, ly, rot, &c[0].x, &c[0].y);
                rot_pt(lx + w, ly, rot, &c[1].x, &c[1].y);
                rot_pt(lx + w, ly + h, rot, &c[2].x, &c[2].y);
                rot_pt(lx, ly + h, rot, &c[3].x, &c[3].y);
                if (!exp) has_clear = 1;
                uint32_t pi = fl_push_pts(L, c, 4);
                FastOp op = {OP_POLYGON, exp, 0, 0, pi, 4, 0, 0, 0, 0, 0, 0, 0, 0};
                PUSH_MOP(op);
            }
        } else if (code == 4 && nvals >= 9) {
            uint8_t exp = ((int)llround(vals[1]) != 0) ? 1 : 0;
            int nv = (int)llround(vals[2]);
            int cc = (nv + 1) * 2;
            if (nv >= 3 && nvals >= 3 + cc) {
                double rot = (nvals > 3 + cc) ? vals[3 + cc] : 0.0;
                Pt2D *pts = (Pt2D *)malloc((size_t)(nv + 1) * sizeof(Pt2D));
                for (int k = 0; k <= nv; k++) {
                    rot_pt(vals[3 + 2 * k] * s, vals[3 + 2 * k + 1] * s, rot, &pts[k].x, &pts[k].y);
                }
                if (!exp) has_clear = 1;
                uint32_t pi = fl_push_pts(L, pts, (uint32_t)(nv + 1));
                free(pts);
                FastOp op = {OP_POLYGON, exp, 0, 0, pi, (uint32_t)(nv + 1), 0, 0, 0, 0, 0, 0, 0, 0};
                PUSH_MOP(op);
            }
        } else if (code == 5 && nvals >= 6) {
            uint8_t exp = ((int)llround(vals[1]) != 0) ? 1 : 0;
            int nv = (int)llround(vals[2]);
            double cx = vals[3] * s, cy = vals[4] * s, diam = vals[5] * s;
            double rot = (nvals >= 7) ? vals[6] : 0.0;
            if (nv >= 3 && diam > GF_EPS) {
                Pt2D *pts = (Pt2D *)malloc((size_t)nv * sizeof(Pt2D));
                double r = 0.5 * diam, step = GF_TWO_PI / (double)nv;
                for (int k = 0; k < nv; k++) {
                    double ang = k * step;
                    rot_pt(cx + r * cos(ang), cy + r * sin(ang), rot, &pts[k].x, &pts[k].y);
                }
                if (!exp) has_clear = 1;
                uint32_t pi = fl_push_pts(L, pts, (uint32_t)nv);
                free(pts);
                FastOp op = {OP_POLYGON, exp, 0, 0, pi, (uint32_t)nv, 0, 0, 0, 0, 0, 0, 0, 0};
                PUSH_MOP(op);
            }
        } else if (code == 6 && nvals >= 9) {
            double cx = vals[1] * s, cy = vals[2] * s, od = vals[3] * s;
            double rt = vals[4] * s, gap = vals[5] * s;
            int max_r = (int)llround(vals[6]);
            double cht = vals[7] * s, chl = vals[8] * s;
            double rot = (nvals >= 10) ? vals[9] : 0.0;
            double rcx, rcy; rot_pt(cx, cy, rot, &rcx, &rcy);
            double cur_od = od;
            for (int ri = 0; ri < max_r; ri++) {
                if (cur_od <= GF_EPS) break;
                double cur_id = cur_od - 2.0 * rt;
                if (cur_id > GF_EPS) {
                    FastOp op = {OP_CIRCLE, 1, 0, 0, 0, 0, rcx, rcy, cur_od, cur_id, 0, 0, 0, 0};
                    PUSH_MOP(op);
                } else {
                    FastOp op = {OP_CIRCLE, 1, 0, 0, 0, 0, rcx, rcy, cur_od, 0, 0, 0, 0, 0};
                    PUSH_MOP(op);
                    break;
                }
                cur_od -= 2.0 * (rt + gap);
            }
            if (cht > GF_EPS && chl > GF_EPS) {
                double hl = 0.5 * chl, ht = 0.5 * cht;
                Pt2D hc[4], vc[4];
                rot_pt(cx - hl, cy - ht, rot, &hc[0].x, &hc[0].y);
                rot_pt(cx + hl, cy - ht, rot, &hc[1].x, &hc[1].y);
                rot_pt(cx + hl, cy + ht, rot, &hc[2].x, &hc[2].y);
                rot_pt(cx - hl, cy + ht, rot, &hc[3].x, &hc[3].y);
                rot_pt(cx - ht, cy - hl, rot, &vc[0].x, &vc[0].y);
                rot_pt(cx + ht, cy - hl, rot, &vc[1].x, &vc[1].y);
                rot_pt(cx + ht, cy + hl, rot, &vc[2].x, &vc[2].y);
                rot_pt(cx - ht, cy + hl, rot, &vc[3].x, &vc[3].y);
                uint32_t p1 = fl_push_pts(L, hc, 4), p2 = fl_push_pts(L, vc, 4);
                FastOp o1 = {OP_POLYGON, 1, 0, 0, p1, 4, 0, 0, 0, 0, 0, 0, 0, 0};
                FastOp o2 = {OP_POLYGON, 1, 0, 0, p2, 4, 0, 0, 0, 0, 0, 0, 0, 0};
                PUSH_MOP(o1); PUSH_MOP(o2);
            }
        } else if (code == 7 && nvals >= 6) {
            double cx = vals[1] * s, cy = vals[2] * s, od = vals[3] * s;
            double id_ = vals[4] * s, gap = vals[5] * s;
            double rot = (nvals >= 7) ? vals[6] : 0.0;
            double ro = 0.5 * od, ri = id_ > 0.0 ? 0.5 * id_ : 0.0, g = 0.5 * gap;
            if (g <= GF_EPS && od > GF_EPS) {
                double rcx, rcy; rot_pt(cx, cy, rot, &rcx, &rcy);
                FastOp op = {OP_CIRCLE, 1, 0, 0, 0, 0, rcx, rcy, od, id_ > 0.0 ? id_ : 0.0, 0, 0, 0, 0};
                PUSH_MOP(op);
            } else if (ro > GF_EPS && ro > ri && g < ro * 0.7071067811865475 - GF_EPS) {
                double u_out = sqrt(fmax(0.0, ro * ro - g * g));
                int has_in = (ri > GF_EPS && g < ri * 0.7071067811865475 - GF_EPS);
                double u_in = has_in ? sqrt(fmax(0.0, ri * ri - g * g)) : g;
                double wcx, wcy; rot_pt(cx, cy, rot, &wcx, &wcy);
                ContourSpan cspans[4];
                const double qcos[4] = {1.0, 0.0, -1.0, 0.0};
                const double qsin[4] = {0.0, 1.0, 0.0, -1.0};
                for (int k = 0; k < 4; k++) {
                    double qco = qcos[k], qsi = qsin[k];
                    double p0x, p0y, p1x, p1y, p2x, p2y, p3x, p3y;
                    rot_pt(cx + u_out * qco - g * qsi, cy + u_out * qsi + g * qco, rot, &p0x, &p0y);
                    rot_pt(cx + g * qco - u_out * qsi, cy + g * qsi + u_out * qco, rot, &p1x, &p1y);
                    ContourSeg sgs[4];
                    uint32_t ns;
                    if (has_in) {
                        rot_pt(cx + g * qco - u_in * qsi, cy + g * qsi + u_in * qco, rot, &p2x, &p2y);
                        rot_pt(cx + u_in * qco - g * qsi, cy + u_in * qsi + g * qco, rot, &p3x, &p3y);
                        sgs[0] = (ContourSeg){1, 0, p0x, p0y, p1x, p1y, wcx, wcy, ro};
                        sgs[1] = (ContourSeg){0, 0, p1x, p1y, p2x, p2y, 0, 0, 0};
                        sgs[2] = (ContourSeg){1, ARC_CW, p2x, p2y, p3x, p3y, wcx, wcy, ri};
                        sgs[3] = (ContourSeg){0, 0, p3x, p3y, p0x, p0y, 0, 0, 0};
                        ns = 4;
                    } else {
                        rot_pt(cx + g * qco - g * qsi, cy + g * qsi + g * qco, rot, &p2x, &p2y);
                        sgs[0] = (ContourSeg){1, 0, p0x, p0y, p1x, p1y, wcx, wcy, ro};
                        sgs[1] = (ContourSeg){0, 0, p1x, p1y, p2x, p2y, 0, 0, 0};
                        sgs[2] = (ContourSeg){0, 0, p2x, p2y, p0x, p0y, 0, 0, 0};
                        ns = 3;
                    }
                    cspans[k].seg_start = fl_push_segs(L, sgs, ns);
                    cspans[k].seg_count = ns;
                    cspans[k].is_poly = 0;
                }
                uint32_t ci = fl_push_contours(L, cspans, 4);
                FastOp op = {OP_REGION, 1, 0, 0, ci, 4, 0, 0, 0, 0, 0, 0, 0, 0};
                PUSH_MOP(op);
            }
        }
        #undef PUSH_MOP
    }

    BBox bb = {0, 0, 0, 0, 0};
    for (uint32_t i = 0; i < len; i++) {
        if (ops[i].pol == 1 || !bb.valid) op_expand_bbox(L, &ops[i], &bb);
    }
    *out_ops = ops;
    *out_len = len;
    *out_bb = bb;
    *out_has_clear = has_clear;
}

#endif
