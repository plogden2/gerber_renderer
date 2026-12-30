/* Blazing-fast single-pass C11 RS-274X / Gerber X2 / Gerber X3 parser */
#ifndef GERBER_FAST_GERBER_H
#define GERBER_FAST_GERBER_H

#include "_fast_core.h"

static const double GF_POW10[16] = {
    1.0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7,
    1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15
};
static const double GF_INV_POW10[16] = {
    1.0, 1e-1, 1e-2, 1e-3, 1e-4, 1e-5, 1e-6, 1e-7,
    1e-8, 1e-9, 1e-10, 1e-11, 1e-12, 1e-13, 1e-14, 1e-15
};

enum {
    AP_NONE = 0,
    AP_CIRCLE = 1,
    AP_RECT = 2,
    AP_OBROUND = 3,
    AP_POLY = 4,
    AP_MACRO = 5,
    AP_BLOCK = 6
};

typedef struct {
    int id;
    uint8_t kind;
    double p1, p2, p3, hole_w, hole_h;
    /* Macro fields */
    FastOp *macro_ops;
    uint32_t macro_ops_len;
    BBox macro_bb;
    int macro_has_clear;
    int32_t registered_macro_id; /* -1 until first masked flash */
    /* Block fields */
    FastOp *block_ops;
    uint32_t block_ops_len;
} FastAperture;

typedef struct {
    char *name;
    size_t name_len;
    char *body;
    size_t body_len;
} MacroTemplate;

typedef struct {
    FastOp *ops;
    uint32_t len, cap;
} OpVec;

static inline void ov_init(OpVec *v, uint32_t cap) {
    v->len = 0; v->cap = cap < 16 ? 16 : cap;
    v->ops = (FastOp *)malloc((size_t)v->cap * sizeof(FastOp));
}
static inline void ov_push(OpVec *v, const FastOp *op) {
    if (v->len == v->cap) {
        v->cap *= 2;
        v->ops = (FastOp *)realloc(v->ops, (size_t)v->cap * sizeof(FastOp));
    }
    v->ops[v->len++] = *op;
}
static inline void ov_free(OpVec *v) {
    free(v->ops); v->ops = NULL; v->len = v->cap = 0;
}

typedef struct {
    int block_id;
    OpVec vec;
} BlockFrame;

typedef struct {
    FastLayer *L;
    const char *base_dir;
    int include_depth;

    /* Format & units */
    int trailing_omit;
    int incremental;
    int x_int, x_dec, y_int, y_dec;
    double unit_scale;
    int unit_set;
    double x_mul, y_mul;

    /* Graphics state */
    double cur_x, cur_y;
    int interp;    /* 1=G01, 2=G02, 3=G03 */
    int quad_mode; /* 74 or 75 */
    int modal_d;
    uint8_t polarity; /* 1=dark, 0=clear */
    int mirror;       /* 0=N, 1=X, 2=Y, 3=XY */
    double rot_deg;
    double ap_scale;
    double layer_rot_deg;
    double layer_off_x, layer_off_y;

    /* Image-level legacy transforms */
    int axis_swap;
    double scale_x, scale_y;
    int mirror_img_x, mirror_img_y;
    double img_rot_deg;
    double img_off_x, img_off_y;
    int has_ij;
    char ij_amode, ij_bmode;
    double ij_aoff, ij_boff;

    /* Apertures */
    FastAperture *ap_fast[1024];
    FastAperture **ap_extra;
    uint32_t ap_extra_len, ap_extra_cap;
    FastAperture *cur_ap;

    /* Macros */
    MacroTemplate *macros;
    uint32_t macros_len, macros_cap;

    /* Region builder (compact 16B/pt in L->pts for linear contours; auto-promotes to L->segs on arcs) */
    int in_region;
    int cur_is_poly;
    uint32_t cur_pt_start;
    uint32_t cur_seg_start;
    ContourSpan *reg_contours;
    uint32_t reg_contours_len, reg_contours_cap;
    int has_contour_start;
    double cstart_x, cstart_y;

    /* Inline running bbox (skips second full-layer DRAM pass when no legacy image transforms) */
    BBox run_bb;
    int need_full_bbox;

    /* Block aperture stack */
    BlockFrame *blk_stack;
    uint32_t blk_len, blk_cap;

    /* Step and repeat */
    int sr_active;
    int sr_nx, sr_ny;
    double sr_dx, sr_dy;
    OpVec sr_vec;

    /* Auto knockout */
    int ko_active;
    uint8_t ko_pol;
    double ko_border;
    uint32_t ko_start_idx;
} GerberParser;

static inline void gp_update_muls(GerberParser *gp) {
    int xd = gp->x_dec < 15 ? gp->x_dec : 15;
    int yd = gp->y_dec < 15 ? gp->y_dec : 15;
    gp->x_mul = gp->unit_scale * GF_INV_POW10[xd];
    gp->y_mul = gp->unit_scale * GF_INV_POW10[yd];
}

static inline void ap_free(FastAperture *ap) {
    if (!ap) return;
    free(ap->macro_ops);
    free(ap->block_ops);
    free(ap);
}

static inline FastAperture *gp_get_ap(GerberParser *gp, int id) {
    if (id >= 0 && id < 1024) return gp->ap_fast[id];
    for (uint32_t i = 0; i < gp->ap_extra_len; i++) {
        if (gp->ap_extra[i]->id == id) return gp->ap_extra[i];
    }
    return NULL;
}

static inline void gp_set_ap(GerberParser *gp, int id, FastAperture *ap) {
    ap->id = id;
    if (id >= 0 && id < 1024) {
        if (gp->ap_fast[id]) ap_free(gp->ap_fast[id]);
        gp->ap_fast[id] = ap;
        return;
    }
    for (uint32_t i = 0; i < gp->ap_extra_len; i++) {
        if (gp->ap_extra[i]->id == id) {
            ap_free(gp->ap_extra[i]);
            gp->ap_extra[i] = ap;
            return;
        }
    }
    if (gp->ap_extra_len == gp->ap_extra_cap) {
        uint32_t nc = gp->ap_extra_cap ? gp->ap_extra_cap * 2 : 16;
        gp->ap_extra = (FastAperture **)realloc(gp->ap_extra, (size_t)nc * sizeof(FastAperture *));
        gp->ap_extra_cap = nc;
    }
    gp->ap_extra[gp->ap_extra_len++] = ap;
}

static inline double parse_double_slice(const char *s, const char *end) {
    while (s < end && (*s == ' ' || *s == '\t' || *s == '\r' || *s == '\n')) s++;
    if (s >= end) return 0.0;
    int neg = 0;
    if (*s == '-') { neg = 1; s++; } else if (*s == '+') { s++; }
    double val = 0.0;
    while (s < end && (unsigned)(*s - '0') < 10u) {
        val = val * 10.0 + (*s - '0'); s++;
    }
    if (s < end && *s == '.') {
        s++;
        double frac = 0.1;
        while (s < end && (unsigned)(*s - '0') < 10u) {
            val += (*s - '0') * frac; frac *= 0.1; s++;
        }
    }
    if (s < end && (*s == 'e' || *s == 'E')) {
        s++;
        int eneg = 0;
        if (s < end && *s == '-') { eneg = 1; s++; } else if (s < end && *s == '+') { s++; }
        int ev = 0;
        while (s < end && (unsigned)(*s - '0') < 10u) { ev = ev * 10 + (*s - '0'); s++; }
        if (ev > 0 && ev < 300) val *= pow(10.0, eneg ? -ev : ev);
    }
    return neg ? -val : val;
}

/* SWAR 8-digit & 4-digit fast ASCII integer parsing (exact for all 64-bit inputs on little-endian) */
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
static inline int swar_is_8_digits(uint64_t v) {
    uint64_t m1 = (v & 0xF0F0F0F0F0F0F0F0ULL) ^ 0x3030303030303030ULL;
    uint64_t m2 = ((v + 0x0606060606060606ULL) & 0xF0F0F0F0F0F0F0F0ULL) ^ 0x3030303030303030ULL;
    return (m1 | m2) == 0;
}
static inline uint32_t swar_parse_8_digits(uint64_t v) {
    v -= 0x3030303030303030ULL;
    v = (v * 10 + (v >> 8)) & 0x00FF00FF00FF00FFULL;
    v = (v * 100 + (v >> 16)) & 0x0000FFFF0000FFFFULL;
    return (uint32_t)((v * 10000 + (v >> 32)) & 0xFFFFFFFFULL);
}
static inline int swar_is_4_digits(uint32_t v) {
    uint32_t m1 = (v & 0xF0F0F0F0u) ^ 0x30303030u;
    uint32_t m2 = ((v + 0x06060606u) & 0xF0F0F0F0u) ^ 0x30303030u;
    return (m1 | m2) == 0;
}
static inline uint32_t swar_parse_4_digits(uint32_t v) {
    v -= 0x30303030u;
    v = (v * 10 + (v >> 8)) & 0x00FF00FFu;
    return (v * 100 + (v >> 16)) & 0xFFFFu;
}
#endif

static inline double gp_parse_coord(const char **pp, const char *end,
                                    int int_dig, int dec_dig,
                                    int trailing_omit, double mul, double unit_scale) {
    const char *p = *pp;
    int neg = 0;
    if (__builtin_expect(p < end, 1)) {
        neg = (*p == '-');
        p += neg | (*p == '+');
    }

    const char *dstart = p;
    int64_t ival = 0;
#if defined(__BYTE_ORDER__) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
    if (__builtin_expect(p + 8 <= end, 1)) {
        uint64_t w8;
        memcpy(&w8, p, 8);
        if (swar_is_8_digits(w8)) {
            ival = (int64_t)swar_parse_8_digits(w8);
            p += 8;
        } else {
            uint32_t w4 = (uint32_t)w8;
            if (swar_is_4_digits(w4)) {
                ival = (int64_t)swar_parse_4_digits(w4);
                p += 4;
            }
        }
    }
#endif
    while (p < end) {
        unsigned d = (unsigned)(*p - '0');
        if (d >= 10u) break;
        if (__builtin_expect((p - dstart) < 17, 1)) ival = ival * 10 + d;
        p++;
    }
    int ndig = (int)(p - dstart);
    if (__builtin_expect(p < end && *p == '.', 0)) {
        /* Explicit decimal point */
        p++;
        double fval = (ndig > 17) ? parse_double_slice(dstart, p - 1) : (double)ival;
        double frac = 0.1;
        while (p < end && (unsigned)(*p - '0') < 10u) {
            fval += (*p - '0') * frac;
            frac *= 0.1;
            p++;
        }
        *pp = p;
        return (neg ? -fval : fval) * unit_scale;
    }
    *pp = p;
    if (__builtin_expect(ndig > 17, 0)) {
        double dv = parse_double_slice(dstart, p);
        if (trailing_omit) {
            int total = int_dig + dec_dig;
            if (ndig < total && (total - ndig) < 16) dv *= GF_POW10[total - ndig];
        }
        return (neg ? -dv : dv) * mul;
    }
    double v = (double)ival;
    if (__builtin_expect(trailing_omit, 0)) {
        int total = int_dig + dec_dig;
        if (ndig < total && (total - ndig) < 16) v *= GF_POW10[total - ndig];
    }
    return (neg ? -v : v) * mul;
}

static inline void gp_emit_raw(GerberParser *gp, const FastOp *op_in) {
    FastOp op = *op_in;
    if (gp->blk_len == 0) {
        if (__builtin_expect(gp->layer_rot_deg != 0.0, 0)) {
            Affine2D m = aff_rotation(gp->layer_rot_deg);
            op = transform_fast_op(gp->L, &op, &m, 0);
            gp->need_full_bbox = 1;
        }
        if (__builtin_expect(gp->layer_off_x != 0.0 || gp->layer_off_y != 0.0, 0)) {
            Affine2D m = aff_translation(gp->layer_off_x, gp->layer_off_y);
            op = transform_fast_op(gp->L, &op, &m, 0);
            gp->need_full_bbox = 1;
        }
    }
    if (op.pol == 0) gp->L->has_clear = 1;
    if (__builtin_expect(gp->blk_len > 0, 0)) {
        ov_push(&gp->blk_stack[gp->blk_len - 1].vec, &op);
        gp->need_full_bbox = 1;
    } else if (__builtin_expect(gp->sr_active, 0)) {
        ov_push(&gp->sr_vec, &op);
        gp->need_full_bbox = 1;
    } else {
        fl_push_op(gp->L, &op);
        if (!gp->need_full_bbox) {
            op_expand_bbox(gp->L, &op, &gp->run_bb);
        }
    }
}

static inline void gp_flush_ko_auto(GerberParser *gp) {
    if (!gp->ko_active) return;
    gp->ko_active = 0;
    FastOp *arr = NULL;
    uint32_t len = 0;
    int target_kind = 0; /* 0=top, 1=sr, 2=blk */
    if (gp->blk_len > 0) {
        target_kind = 2;
        arr = gp->blk_stack[gp->blk_len - 1].vec.ops;
        len = gp->blk_stack[gp->blk_len - 1].vec.len;
    } else if (gp->sr_active) {
        target_kind = 1;
        arr = gp->sr_vec.ops;
        len = gp->sr_vec.len;
    } else {
        target_kind = 0;
        arr = gp->L->ops;
        len = gp->L->ops_len;
    }
    if (gp->ko_start_idx >= len) return;
    BBox bb = {0, 0, 0, 0, 0};
    for (uint32_t i = gp->ko_start_idx; i < len; i++) {
        op_expand_bbox(gp->L, &arr[i], &bb);
    }
    if (!bb.valid) return;
    double x0 = bb.min_x - gp->ko_border, y0 = bb.min_y - gp->ko_border;
    double x1 = bb.max_x + gp->ko_border, y1 = bb.max_y + gp->ko_border;
    FastOp rop = {OP_RECT, gp->ko_pol, 0, 0, 0, 0,
                  0.5 * (x0 + x1), 0.5 * (y0 + y1), x1 - x0, y1 - y0, 0, 0, 0, 0};
    if (gp->ko_pol == 0) gp->L->has_clear = 1;
    gp->need_full_bbox = 1;
    uint32_t idx = gp->ko_start_idx;
    if (target_kind == 0) {
        fl_push_op(gp->L, &rop);
        memmove(gp->L->ops + idx + 1, gp->L->ops + idx, (size_t)(gp->L->ops_len - 1 - idx) * sizeof(FastOp));
        gp->L->ops[idx] = rop;
    } else if (target_kind == 1) {
        ov_push(&gp->sr_vec, &rop);
        memmove(gp->sr_vec.ops + idx + 1, gp->sr_vec.ops + idx, (size_t)(gp->sr_vec.len - 1 - idx) * sizeof(FastOp));
        gp->sr_vec.ops[idx] = rop;
    } else {
        OpVec *bv = &gp->blk_stack[gp->blk_len - 1].vec;
        ov_push(bv, &rop);
        memmove(bv->ops + idx + 1, bv->ops + idx, (size_t)(bv->len - 1 - idx) * sizeof(FastOp));
        bv->ops[idx] = rop;
    }
}

static inline void gp_flush_sr(GerberParser *gp) {
    if (!gp->sr_active) return;
    gp_flush_ko_auto(gp);
    int nx = gp->sr_nx, ny = gp->sr_ny;
    double dx = gp->sr_dx, dy = gp->sr_dy;
    uint32_t n = gp->sr_vec.len;
    FastOp *ops = gp->sr_vec.ops;
    gp->sr_active = 0;
    gp->sr_vec.len = 0;
    if (n == 0) return;

    if (nx <= 1 && ny <= 1) {
        for (uint32_t i = 0; i < n; i++) {
            if (gp->blk_len > 0) ov_push(&gp->blk_stack[gp->blk_len - 1].vec, &ops[i]);
            else fl_push_op(gp->L, &ops[i]);
        }
        return;
    }
    for (int ix = 0; ix < nx; ix++) {
        double tx = ix * dx;
        for (int iy = 0; iy < ny; iy++) {
            double ty = iy * dy;
            if (tx == 0.0 && ty == 0.0) {
                for (uint32_t i = 0; i < n; i++) {
                    if (gp->blk_len > 0) ov_push(&gp->blk_stack[gp->blk_len - 1].vec, &ops[i]);
                    else fl_push_op(gp->L, &ops[i]);
                }
            } else {
                Affine2D m = aff_translation(tx, ty);
                for (uint32_t i = 0; i < n; i++) {
                    FastOp t = transform_fast_op(gp->L, &ops[i], &m, 0);
                    if (gp->blk_len > 0) ov_push(&gp->blk_stack[gp->blk_len - 1].vec, &t);
                    else fl_push_op(gp->L, &t);
                }
            }
        }
    }
}

static inline void gp_push_seg(GerberParser *gp, const ContourSeg *sg) {
    FastLayer *L = gp->L;
    if (__builtin_expect(L->segs_len == L->segs_cap, 0)) {
        uint32_t nc = L->segs_cap ? L->segs_cap * 2 : 1024;
        L->segs = (ContourSeg *)realloc(L->segs, (size_t)nc * sizeof(ContourSeg));
        L->segs_cap = nc;
    }
    L->segs[L->segs_len++] = *sg;
}

static inline void gp_push_pt(GerberParser *gp, double x, double y) {
    FastLayer *L = gp->L;
    if (__builtin_expect(L->pts_len == L->pts_cap, 0)) {
        uint32_t nc = L->pts_cap ? L->pts_cap * 2 : 1024;
        L->pts = (Pt2D *)realloc(L->pts, (size_t)nc * sizeof(Pt2D));
        L->pts_cap = nc;
    }
    L->pts[L->pts_len].x = x;
    L->pts[L->pts_len].y = y;
    L->pts_len++;
}

static void gp_promote_contour_to_segs(GerberParser *gp) {
    FastLayer *L = gp->L;
    gp->cur_is_poly = 0;
    gp->cur_seg_start = L->segs_len;
    uint32_t pc = L->pts_len - gp->cur_pt_start;
    if (pc >= 2) {
        for (uint32_t k = 0; k + 1 < pc; k++) {
            Pt2D p0 = L->pts[gp->cur_pt_start + k];
            Pt2D p1 = L->pts[gp->cur_pt_start + k + 1];
            ContourSeg sg = {0, 0, p0.x, p0.y, p1.x, p1.y, 0, 0, 0};
            gp_push_seg(gp, &sg);
        }
    }
    L->pts_len = gp->cur_pt_start;
}

static inline void gp_close_contour(GerberParser *gp) {
    FastLayer *L = gp->L;
    if (__builtin_expect(gp->cur_is_poly, 1)) {
        uint32_t pc = L->pts_len - gp->cur_pt_start;
        if (pc >= 2) {
            if (pc >= 3) {
                Pt2D p0 = L->pts[gp->cur_pt_start];
                Pt2D pl = L->pts[L->pts_len - 1];
                double dx = pl.x - p0.x, dy = pl.y - p0.y;
                if (dx * dx + dy * dy <= 1e-14) {
                    L->pts_len--;
                    pc--;
                }
            }
            if (gp->reg_contours_len == gp->reg_contours_cap) {
                gp->reg_contours_cap = gp->reg_contours_cap ? gp->reg_contours_cap * 2 : 8;
                gp->reg_contours = (ContourSpan *)realloc(gp->reg_contours, (size_t)gp->reg_contours_cap * sizeof(ContourSpan));
            }
            gp->reg_contours[gp->reg_contours_len++] = (ContourSpan){gp->cur_pt_start, pc, 1};
        } else if (pc == 1) {
            L->pts_len = gp->cur_pt_start;
        }
    } else {
        uint32_t scount = L->segs_len - gp->cur_seg_start;
        if (scount > 0) {
            if (gp->has_contour_start) {
                const ContourSeg *last = &L->segs[L->segs_len - 1];
                double dx = last->x2 - gp->cstart_x, dy = last->y2 - gp->cstart_y;
                if (dx * dx + dy * dy > 1e-14) {
                    ContourSeg cl = {0, 0, last->x2, last->y2, gp->cstart_x, gp->cstart_y, 0, 0, 0};
                    gp_push_seg(gp, &cl);
                    scount++;
                }
            }
            if (gp->reg_contours_len == gp->reg_contours_cap) {
                gp->reg_contours_cap = gp->reg_contours_cap ? gp->reg_contours_cap * 2 : 8;
                gp->reg_contours = (ContourSpan *)realloc(gp->reg_contours, (size_t)gp->reg_contours_cap * sizeof(ContourSpan));
            }
            gp->reg_contours[gp->reg_contours_len++] = (ContourSpan){gp->cur_seg_start, scount, 0};
            gp->need_full_bbox = 1;
        }
    }
    gp->cur_is_poly = 1;
    gp->cur_pt_start = L->pts_len;
    gp->cur_seg_start = L->segs_len;
    gp->has_contour_start = 0;
}

static inline void gp_flush_region(GerberParser *gp) {
    if (!gp->in_region) return;
    gp_close_contour(gp);
    if (gp->reg_contours_len > 0) {
        uint32_t ci = fl_push_contours(gp->L, gp->reg_contours, gp->reg_contours_len);
        FastOp op = {OP_REGION, gp->polarity, 0, 0, ci, gp->reg_contours_len, 0, 0, 0, 0, 0, 0, 0, 0};
        gp_emit_raw(gp, &op);
    }
    gp->reg_contours_len = 0;
    gp->in_region = 0;
}

static inline void gp_flash_aperture(GerberParser *gp, FastAperture *ap, double fx, double fy) {
    if (!ap) return;
    double sc = gp->ap_scale;
    uint8_t pol = gp->polarity;
    int flips = (gp->mirror == 1 || gp->mirror == 2);

    if (ap->kind == AP_CIRCLE) {
        double rot = (ap->hole_h > 0.0) ? gp->rot_deg : 0.0;
        FastOp op = {OP_CIRCLE, pol, 0, 0, 0, 0, fx, fy, ap->p1 * sc, ap->hole_w * sc, ap->hole_h * sc, rot, 0, 0};
        gp_emit_raw(gp, &op);
    } else if (ap->kind == AP_RECT) {
        FastOp op = {OP_RECT, pol, 0, 0, 0, 0, fx, fy, ap->p1 * sc, ap->p2 * sc, ap->hole_w * sc, ap->hole_h * sc, gp->rot_deg, 0};
        gp_emit_raw(gp, &op);
    } else if (ap->kind == AP_OBROUND) {
        FastOp op = {OP_OBROUND, pol, 0, 0, 0, 0, fx, fy, ap->p1 * sc, ap->p2 * sc, ap->hole_w * sc, ap->hole_h * sc, gp->rot_deg, 0};
        gp_emit_raw(gp, &op);
    } else if (ap->kind == AP_POLY) {
        if (flips || gp->rot_deg != 0.0) {
            Affine2D m = aff_from_flash(fx, fy, gp->mirror, gp->rot_deg, sc);
            FastOp base = {OP_POLY, pol, 0, 0, 0, (uint32_t)ap->p2, 0, 0, ap->p1, ap->p3, ap->hole_w, ap->hole_h, 0, 0};
            FastOp t = transform_fast_op(gp->L, &base, &m, 0);
            gp_emit_raw(gp, &t);
        } else {
            FastOp op = {OP_POLY, pol, 0, 0, 0, (uint32_t)ap->p2, fx, fy, ap->p1 * sc, ap->p3, ap->hole_w * sc, ap->hole_h * sc, 0, 0};
            gp_emit_raw(gp, &op);
        }
    } else if (ap->kind == AP_MACRO) {
        if (ap->macro_ops_len == 0) return;
        Affine2D m = aff_from_flash(fx, fy, gp->mirror, gp->rot_deg, sc);
        if (!ap->macro_has_clear) {
            for (uint32_t i = 0; i < ap->macro_ops_len; i++) {
                FastOp t = transform_fast_op(gp->L, &ap->macro_ops[i], &m, 0);
                t.pol = pol;
                gp_emit_raw(gp, &t);
            }
        } else {
            if (ap->registered_macro_id < 0) {
                FastLayer *L = gp->L;
                uint32_t mstart = L->mops_len;
                if (L->mops_len + ap->macro_ops_len > L->mops_cap) {
                    uint32_t nc = L->mops_cap ? L->mops_cap * 2 : 64;
                    while (nc < L->mops_len + ap->macro_ops_len) nc *= 2;
                    L->mops = (FastOp *)realloc(L->mops, (size_t)nc * sizeof(FastOp));
                    L->mops_cap = nc;
                }
                memcpy(L->mops + mstart, ap->macro_ops, (size_t)ap->macro_ops_len * sizeof(FastOp));
                L->mops_len += ap->macro_ops_len;
                if (L->mmacros_len == L->mmacros_cap) {
                    uint32_t nc = L->mmacros_cap ? L->mmacros_cap * 2 : 16;
                    L->mmacros = (MaskedMacroEntry *)realloc(L->mmacros, (size_t)nc * sizeof(MaskedMacroEntry));
                    L->mmacros_cap = nc;
                }
                uint32_t mid = L->mmacros_len++;
                L->mmacros[mid].has_bbox = ap->macro_bb.valid;
                L->mmacros[mid].min_x = ap->macro_bb.min_x;
                L->mmacros[mid].min_y = ap->macro_bb.min_y;
                L->mmacros[mid].max_x = ap->macro_bb.max_x;
                L->mmacros[mid].max_y = ap->macro_bb.max_y;
                L->mmacros[mid].op_start = mstart;
                L->mmacros[mid].op_count = ap->macro_ops_len;
                ap->registered_macro_id = (int32_t)mid;
            }
            FastOp op = {OP_MACRO_MASKED, pol, 0, 0, (uint32_t)ap->registered_macro_id, 0,
                         m.e, m.f, m.a, m.b, m.c, m.d, 0, 0};
            gp_emit_raw(gp, &op);
        }
    } else if (ap->kind == AP_BLOCK) {
        if (ap->block_ops_len == 0) return;
        Affine2D m = aff_from_flash(fx, fy, gp->mirror, gp->rot_deg, sc);
        int inv = (pol == 0);
        for (uint32_t i = 0; i < ap->block_ops_len; i++) {
            FastOp t = transform_fast_op(gp->L, &ap->block_ops[i], &m, inv);
            gp_emit_raw(gp, &t);
        }
    }
}

static void gp_parse_buffer(GerberParser *gp, const char *buf, size_t len);

static void gp_handle_ext_stmt(GerberParser *gp, const char *s, const char *e) {
    while (s < e && (*s == ' ' || *s == '\t' || *s == '\r' || *s == '\n')) s++;
    while (e > s && (e[-1] == ' ' || e[-1] == '\t' || e[-1] == '\r' || e[-1] == '\n')) e--;
    size_t n = (size_t)(e - s);
    if (n < 2) return;

    char c0 = s[0], c1 = s[1];
    if (c0 == 'F' && c1 == 'S') {
        const char *p = s + 2;
        if (p < e && (*p == 'L' || *p == 'T')) { gp->trailing_omit = (*p == 'T'); p++; }
        if (p < e && (*p == 'A' || *p == 'I')) { gp->incremental = (*p == 'I'); p++; }
        while (p < e) {
            if (*p == 'X' && p + 2 < e && (unsigned)(p[1] - '0') < 10u && (unsigned)(p[2] - '0') < 10u) {
                gp->x_int = p[1] - '0'; gp->x_dec = p[2] - '0'; p += 3;
            } else if (*p == 'Y' && p + 2 < e && (unsigned)(p[1] - '0') < 10u && (unsigned)(p[2] - '0') < 10u) {
                gp->y_int = p[1] - '0'; gp->y_dec = p[2] - '0'; p += 3;
            } else {
                p++;
            }
        }
        gp_update_muls(gp);
        return;
    }
    if (c0 == 'M' && c1 == 'O') {
        if (n >= 4 && s[2] == 'I' && s[3] == 'N') {
            gp->unit_scale = 25.4;
            if (!gp->unit_set) { gp->L->is_inch = 1; gp->unit_set = 1; }
            gp_update_muls(gp);
        } else if (n >= 4 && s[2] == 'M' && s[3] == 'M') {
            gp->unit_scale = 1.0;
            if (!gp->unit_set) { gp->L->is_inch = 0; gp->unit_set = 1; }
            gp_update_muls(gp);
        }
        return;
    }
    if (c0 == 'A' && c1 == 'D' && n >= 4 && s[2] == 'D') {
        const char *p = s + 3;
        int ap_id = 0;
        while (p < e && (unsigned)(*p - '0') < 10u) { ap_id = ap_id * 10 + (*p - '0'); p++; }
        const char *tstart = p;
        const char *comma = (const char *)memchr(p, ',', (size_t)(e - p));
        const char *tend = comma ? comma : e;
        while (tend > tstart && (tend[-1] == ' ' || tend[-1] == '\t')) tend--;
        size_t tlen = (size_t)(tend - tstart);

        double params[64];
        int nparams = 0;
        if (comma) {
            const char *q = comma + 1;
            while (q < e && nparams < 64) {
                const char *xp = (const char *)memchr(q, 'X', (size_t)(e - q));
                const char *xe = xp ? xp : e;
                if (xe > q) params[nparams++] = parse_double_slice(q, xe);
                q = xp ? (xp + 1) : e;
            }
        }
        double us = gp->unit_scale;
        if (tlen == 1 && *tstart == 'C' && nparams >= 1) {
            FastAperture *ap = (FastAperture *)calloc(1, sizeof(FastAperture));
            ap->kind = AP_CIRCLE; ap->p1 = params[0] * us;
            ap->hole_w = nparams >= 2 ? params[1] * us : 0.0;
            ap->hole_h = nparams >= 3 ? params[2] * us : 0.0;
            gp_set_ap(gp, ap_id, ap);
        } else if (tlen == 1 && *tstart == 'R' && nparams >= 2) {
            FastAperture *ap = (FastAperture *)calloc(1, sizeof(FastAperture));
            ap->kind = AP_RECT; ap->p1 = params[0] * us; ap->p2 = params[1] * us;
            ap->hole_w = nparams >= 3 ? params[2] * us : 0.0;
            ap->hole_h = nparams >= 4 ? params[3] * us : 0.0;
            gp_set_ap(gp, ap_id, ap);
        } else if (tlen == 1 && *tstart == 'O' && nparams >= 2) {
            FastAperture *ap = (FastAperture *)calloc(1, sizeof(FastAperture));
            ap->kind = AP_OBROUND; ap->p1 = params[0] * us; ap->p2 = params[1] * us;
            ap->hole_w = nparams >= 3 ? params[2] * us : 0.0;
            ap->hole_h = nparams >= 4 ? params[3] * us : 0.0;
            gp_set_ap(gp, ap_id, ap);
        } else if (tlen == 1 && *tstart == 'P' && nparams >= 2) {
            FastAperture *ap = (FastAperture *)calloc(1, sizeof(FastAperture));
            ap->kind = AP_POLY; ap->p1 = params[0] * us;
            int nv = (int)llround(params[1]); if (nv < 3) nv = 3;
            ap->p2 = (double)nv;
            ap->p3 = nparams >= 3 ? params[2] : 0.0;
            ap->hole_w = nparams >= 4 ? params[3] * us : 0.0;
            ap->hole_h = nparams >= 5 ? params[4] * us : 0.0;
            gp_set_ap(gp, ap_id, ap);
        } else {
            /* Search macro templates (latest definition wins) */
            for (int mi = (int)gp->macros_len - 1; mi >= 0; mi--) {
                if (gp->macros[mi].name_len == tlen && memcmp(gp->macros[mi].name, tstart, tlen) == 0) {
                    FastAperture *ap = (FastAperture *)calloc(1, sizeof(FastAperture));
                    ap->kind = AP_MACRO;
                    ap->registered_macro_id = -1;
                    eval_macro_body_c(gp->L, gp->macros[mi].body, gp->macros[mi].body_len,
                                      params, nparams, us,
                                      &ap->macro_ops, &ap->macro_ops_len,
                                      &ap->macro_bb, &ap->macro_has_clear);
                    gp_set_ap(gp, ap_id, ap);
                    break;
                }
            }
        }
        return;
    }
    if (c0 == 'A' && c1 == 'B') {
        if (n == 2) {
            if (gp->blk_len > 0) {
                BlockFrame *bf = &gp->blk_stack[--gp->blk_len];
                FastAperture *ap = (FastAperture *)calloc(1, sizeof(FastAperture));
                ap->kind = AP_BLOCK;
                ap->block_ops = bf->vec.ops;
                ap->block_ops_len = bf->vec.len;
                gp_set_ap(gp, bf->block_id, ap);
            }
        } else if (n >= 4 && s[2] == 'D') {
            int bid = 0;
            const char *p = s + 3;
            while (p < e && (unsigned)(*p - '0') < 10u) { bid = bid * 10 + (*p - '0'); p++; }
            if (gp->blk_len == gp->blk_cap) {
                gp->blk_cap = gp->blk_cap ? gp->blk_cap * 2 : 8;
                gp->blk_stack = (BlockFrame *)realloc(gp->blk_stack, (size_t)gp->blk_cap * sizeof(BlockFrame));
            }
            gp->blk_stack[gp->blk_len].block_id = bid;
            ov_init(&gp->blk_stack[gp->blk_len].vec, 32);
            gp->blk_len++;
        }
        return;
    }
    if (c0 == 'S' && c1 == 'R') {
        gp_flush_sr(gp);
        if (n > 2) {
            int nx = 1, ny = 1; double dx = 0.0, dy = 0.0;
            const char *p = s + 2;
            while (p < e) {
                char ch = *p++;
                const char *ns = p;
                while (p < e && (*p == '+' || *p == '-' || *p == '.' || (unsigned)(*p - '0') < 10u)) p++;
                if (ch == 'X') nx = (int)llround(parse_double_slice(ns, p));
                else if (ch == 'Y') ny = (int)llround(parse_double_slice(ns, p));
                else if (ch == 'I') dx = parse_double_slice(ns, p) * gp->unit_scale;
                else if (ch == 'J') dy = parse_double_slice(ns, p) * gp->unit_scale;
            }
            if (nx > 1 || ny > 1) {
                gp->sr_active = 1; gp->sr_nx = nx; gp->sr_ny = ny; gp->sr_dx = dx; gp->sr_dy = dy;
                gp->sr_vec.len = 0;
            }
        }
        return;
    }
    if (c0 == 'L' && c1 == 'P' && n >= 3) {
        if (s[2] == 'C') gp->polarity = 0;
        else if (s[2] == 'D') gp->polarity = 1;
        return;
    }
    if (c0 == 'L' && c1 == 'M' && n >= 3) {
        if (n >= 4 && s[2] == 'X' && s[3] == 'Y') gp->mirror = 3;
        else if (s[2] == 'X') gp->mirror = 1;
        else if (s[2] == 'Y') gp->mirror = 2;
        else if (s[2] == 'N') gp->mirror = 0;
        return;
    }
    if (c0 == 'L' && c1 == 'R') { gp->rot_deg = parse_double_slice(s + 2, e); return; }
    if (c0 == 'L' && c1 == 'S') { gp->ap_scale = parse_double_slice(s + 2, e); return; }
    if (c0 == 'R' && c1 == 'O') { gp->layer_rot_deg = parse_double_slice(s + 2, e); return; }
    if (c0 == 'I' && c1 == 'P' && n >= 5) {
        if (s[2] == 'N' && s[3] == 'E' && s[4] == 'G') { gp->L->image_polarity = 0; gp->L->has_clear = 1; }
        else if (s[2] == 'P' && s[3] == 'O' && s[4] == 'S') gp->L->image_polarity = 1;
        return;
    }
    if (c0 == 'I' && c1 == 'R') { gp->img_rot_deg = parse_double_slice(s + 2, e); return; }
    if (c0 == 'M' && c1 == 'I') {
        const char *p = s + 2;
        while (p + 1 < e) {
            if (*p == 'A') { gp->mirror_img_x = (p[1] == '1'); p += 2; }
            else if (*p == 'B') { gp->mirror_img_y = (p[1] == '1'); p += 2; }
            else p++;
        }
        return;
    }
    if ((c0 == 'O' && c1 == 'F') || (c0 == 'I' && c1 == 'O')) {
        int is_io = (c0 == 'I');
        const char *p = s + 2;
        while (p < e) {
            char ch = *p++;
            const char *ns = p;
            while (p < e && (*p == '+' || *p == '-' || *p == '.' || (unsigned)(*p - '0') < 10u)) p++;
            double v = parse_double_slice(ns, p) * gp->unit_scale;
            if (ch == 'A') { if (is_io) gp->img_off_x = v; else gp->layer_off_x = v; }
            else if (ch == 'B') { if (is_io) gp->img_off_y = v; else gp->layer_off_y = v; }
        }
        return;
    }
    if (c0 == 'S' && c1 == 'F') {
        const char *p = s + 2;
        while (p < e) {
            char ch = *p++;
            const char *ns = p;
            while (p < e && (*p == '+' || *p == '-' || *p == '.' || (unsigned)(*p - '0') < 10u)) p++;
            double v = parse_double_slice(ns, p);
            if (ch == 'A') gp->scale_x = v;
            else if (ch == 'B') gp->scale_y = v;
        }
        return;
    }
    if (c0 == 'A' && c1 == 'S' && n >= 6) {
        if (s[2] == 'A' && s[3] == 'Y') gp->axis_swap = 1;
        else if (s[2] == 'A' && s[3] == 'X') gp->axis_swap = 0;
        return;
    }
    if (c0 == 'I' && c1 == 'J') {
        gp->has_ij = 1; gp->ij_amode = 0; gp->ij_bmode = 0; gp->ij_aoff = 0.0; gp->ij_boff = 0.0;
        const char *p = s + 2;
        while (p < e) {
            char ch = *p++;
            if (ch == 'A' || ch == 'B') {
                char mode = 0;
                if (p < e && (*p == 'L' || *p == 'C')) mode = *p++;
                const char *ns = p;
                while (p < e && (*p == '+' || *p == '-' || *p == '.' || (unsigned)(*p - '0') < 10u)) p++;
                double off = (p > ns) ? parse_double_slice(ns, p) * gp->unit_scale : 0.0;
                if (ch == 'A') { gp->ij_amode = mode; gp->ij_aoff = off; }
                else { gp->ij_bmode = mode; gp->ij_boff = off; }
            }
        }
        return;
    }
    if (c0 == 'K' && c1 == 'O') {
        gp_flush_ko_auto(gp);
        if (n >= 4 && (s[2] == 'C' || s[2] == 'D')) {
            uint8_t kpol = (s[2] == 'C') ? 0 : 1;
            if (s[3] == 'K') {
                gp->ko_active = 1; gp->ko_pol = kpol;
                gp->ko_border = parse_double_slice(s + 4, e) * gp->unit_scale;
                if (gp->blk_len > 0) gp->ko_start_idx = gp->blk_stack[gp->blk_len - 1].vec.len;
                else if (gp->sr_active) gp->ko_start_idx = gp->sr_vec.len;
                else gp->ko_start_idx = gp->L->ops_len;
            } else {
                double kx = 0, ky = 0, kw = 0, kh = 0;
                const char *p = s + 3;
                while (p < e) {
                    char ch = *p++;
                    const char *ns = p;
                    while (p < e && (*p == '+' || *p == '-' || *p == '.' || (unsigned)(*p - '0') < 10u)) p++;
                    double v = parse_double_slice(ns, p) * gp->unit_scale;
                    if (ch == 'X') kx = v; else if (ch == 'Y') ky = v;
                    else if (ch == 'I') kw = v; else if (ch == 'J') kh = v;
                }
                if (kw > 0.0 && kh > 0.0) {
                    FastOp rop = {OP_RECT, kpol, 0, 0, 0, 0, kx + 0.5 * kw, ky + 0.5 * kh, kw, kh, 0, 0, 0, 0};
                    gp_emit_raw(gp, &rop);
                }
            }
        }
        return;
    }
    if (c0 == 'I' && c1 == 'F' && gp->base_dir && gp->include_depth < 8 && n > 2) {
        size_t dlen = strlen(gp->base_dir);
        size_t flen = n - 2;
        char *path = (char *)malloc(dlen + flen + 2);
        memcpy(path, gp->base_dir, dlen);
        path[dlen] = '/';
        memcpy(path + dlen + 1, s + 2, flen);
        path[dlen + 1 + flen] = '\0';
        FILE *fp = fopen(path, "rb");
        free(path);
        if (fp) {
            fseek(fp, 0, SEEK_END);
            long fsz = ftell(fp);
            fseek(fp, 0, SEEK_SET);
            if (fsz > 0) {
                char *ibuf = (char *)malloc((size_t)fsz);
                size_t rd = fread(ibuf, 1, (size_t)fsz, fp);
                gp->include_depth++;
                gp_parse_buffer(gp, ibuf, rd);
                gp->include_depth--;
                free(ibuf);
            }
            fclose(fp);
        }
        return;
    }
    if (c0 == 'T' && c1 == 'F' && n >= 4 && s[2] == '.') {
        const char *cm = (const char *)memchr(s + 3, ',', n - 3);
        if (cm) fl_add_attr(gp->L, s + 3, (size_t)(cm - (s + 3)), cm + 1, (size_t)(e - (cm + 1)));
        else fl_add_attr(gp->L, s + 3, n - 3, "", 0);
        return;
    }
}

static void gp_parse_buffer(GerberParser *gp, const char *buf, size_t len) {
    const char *p = buf;
    const char *end = buf + len;

    while (p < end) {
        char ch = *p;
        if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n') { p++; continue; }

        /* Ultra-hot G36 linear polygon vertex inner loop (99% of huge region files) */
        if (__builtin_expect((ch == 'X' || ch == 'Y') && gp->in_region && gp->cur_is_poly &&
                             gp->interp == 1 && !gp->trailing_omit && !gp->incremental &&
                             gp->has_contour_start, 0)) {
            FastLayer *L = gp->L;
            double x_mul = gp->x_mul, y_mul = gp->y_mul, us = gp->unit_scale;
            double cx = gp->cur_x, cy = gp->cur_y;
            for (;;) {
                const char *cmd_start = p;
                double nx = cx, ny = cy;
                if (*p == 'X') {
                    p++;
                    nx = gp_parse_coord(&p, end, 0, 0, 0, x_mul, us);
                }
                if (p < end && *p == 'Y') {
                    p++;
                    ny = gp_parse_coord(&p, end, 0, 0, 0, y_mul, us);
                }
                if (p + 3 < end && p[0] == 'D' && p[1] == '0' && p[2] == '1' && p[3] == '*') {
                    p += 4;
                    gp->modal_d = 1;
                } else if (p + 2 < end && p[0] == 'D' && p[1] == '1' && p[2] == '*') {
                    p += 3;
                    gp->modal_d = 1;
                } else if (p < end && *p == '*' && gp->modal_d == 1) {
                    p++;
                } else {
                    p = cmd_start;
                    break;
                }
                if (__builtin_expect(fabs(nx - cx) > 1e-12 || fabs(ny - cy) > 1e-12, 1)) {
                    if (__builtin_expect(L->pts_len == L->pts_cap, 0)) {
                        uint32_t nc = L->pts_cap ? L->pts_cap * 2 : 1024;
                        L->pts = (Pt2D *)realloc(L->pts, (size_t)nc * sizeof(Pt2D));
                        L->pts_cap = nc;
                    }
                    L->pts[L->pts_len].x = nx;
                    L->pts[L->pts_len].y = ny;
                    L->pts_len++;
                }
                cx = nx; cy = ny;
                while (p < end && (*p == '\r' || *p == '\n' || *p == ' ' || *p == '\t')) p++;
                if (p >= end || (*p != 'X' && *p != 'Y')) break;
            }
            gp->cur_x = cx; gp->cur_y = cy;
            if (p >= end) break;
            ch = *p;
        }

        if (ch == '%') {
            p++;
            const char *close = (const char *)memchr(p, '%', (size_t)(end - p));
            const char *be = close ? close : end;
            /* Trim leading whitespace inside %...% */
            const char *bs = p;
            while (bs < be && (*bs == ' ' || *bs == '\t' || *bs == '\r' || *bs == '\n')) bs++;
            if (be - bs >= 2 && bs[0] == 'A' && bs[1] == 'M') {
                const char *star = (const char *)memchr(bs + 2, '*', (size_t)(be - (bs + 2)));
                if (star) {
                    const char *ns = bs + 2, *ne = star;
                    while (ns < ne && (*ns == ' ' || *ns == '\t' || *ns == '\r' || *ns == '\n')) ns++;
                    while (ne > ns && (ne[-1] == ' ' || ne[-1] == '\t' || ne[-1] == '\r' || ne[-1] == '\n')) ne--;
                    if (gp->macros_len == gp->macros_cap) {
                        gp->macros_cap = gp->macros_cap ? gp->macros_cap * 2 : 16;
                        gp->macros = (MacroTemplate *)realloc(gp->macros, (size_t)gp->macros_cap * sizeof(MacroTemplate));
                    }
                    MacroTemplate *mt = &gp->macros[gp->macros_len++];
                    mt->name_len = (size_t)(ne - ns);
                    mt->name = (char *)malloc(mt->name_len + 1);
                    memcpy(mt->name, ns, mt->name_len); mt->name[mt->name_len] = '\0';
                    mt->body_len = (size_t)(be - (star + 1));
                    mt->body = (char *)malloc(mt->body_len + 1);
                    memcpy(mt->body, star + 1, mt->body_len); mt->body[mt->body_len] = '\0';
                }
            } else {
                const char *q = bs;
                while (q < be) {
                    const char *st = (const char *)memchr(q, '*', (size_t)(be - q));
                    const char *se = st ? st : be;
                    gp_handle_ext_stmt(gp, q, se);
                    q = st ? (st + 1) : be;
                }
            }
            p = close ? (close + 1) : end;
            continue;
        }

        /* Regular '*' command: single-pass direct scan until '*' (no memchr double-scan!) */
        if (__builtin_expect(ch == 'G' && p + 2 <= end &&
            ((p + 3 <= end && p[1] == '0' && p[2] == '4') ||
             (p[1] == '4' && (p + 2 == end || (unsigned)(p[2] - '0') >= 10u))), 0)) {
            const char *star = (const char *)memchr(p, '*', (size_t)(end - p));
            const char *ce = star ? star : end;
            const char *q = p + 2;
            if (q < ce && *q == '4') q++;
            while (q < ce && (*q == ' ' || *q == '\t')) q++;
            if (q + 6 < ce && q[0] == '#' && q[1] == '@' && q[2] == '!') {
                q += 3;
                while (q < ce && (*q == ' ' || *q == '\t')) q++;
                if (q + 3 < ce && q[0] == 'T' && q[1] == 'F' && q[2] == '.') {
                    q += 3;
                    const char *cm = (const char *)memchr(q, ',', (size_t)(ce - q));
                    if (cm) fl_add_attr(gp->L, q, (size_t)(cm - q), cm + 1, (size_t)(ce - (cm + 1)));
                }
            }
            p = star ? (star + 1) : end;
            continue;
        }

        /* Hot single-pass command parse directly up to '*' */
        int d_code = -1, m_code = -1;
        int has_x = 0, has_y = 0, has_i = 0, has_j = 0;
        double vx = 0.0, vy = 0.0, vi = 0.0, vj = 0.0;

        while (p < end) {
            char ltr = *p++;
            if (ltr == '*') break;
            if (ltr == 'X') {
                vx = gp_parse_coord(&p, end, gp->x_int, gp->x_dec, gp->trailing_omit, gp->x_mul, gp->unit_scale);
                has_x = 1;
            } else if (ltr == 'Y') {
                vy = gp_parse_coord(&p, end, gp->y_int, gp->y_dec, gp->trailing_omit, gp->y_mul, gp->unit_scale);
                has_y = 1;
            } else if (ltr == 'D') {
                int v = 0;
                while (p < end && (unsigned)(*p - '0') < 10u) { v = v * 10 + (*p - '0'); p++; }
                d_code = v;
            } else if (ltr == 'I') {
                vi = gp_parse_coord(&p, end, gp->x_int, gp->x_dec, gp->trailing_omit, gp->x_mul, gp->unit_scale);
                has_i = 1;
            } else if (ltr == 'J') {
                vj = gp_parse_coord(&p, end, gp->y_int, gp->y_dec, gp->trailing_omit, gp->y_mul, gp->unit_scale);
                has_j = 1;
            } else if (ltr == 'G') {
                int g = 0;
                while (p < end && (unsigned)(*p - '0') < 10u) { g = g * 10 + (*p - '0'); p++; }
                if (g == 1) gp->interp = 1;
                else if (g == 2) gp->interp = 2;
                else if (g == 3) gp->interp = 3;
                else if (g == 36) {
                    FastLayer *L = gp->L;
                    if (__builtin_expect(L->pts_cap == 0, 0)) {
                        uint32_t est = (uint32_t)((size_t)(end - p) / 24) + 256;
                        if (est < 1024) est = 1024;
                        if (est > 1048576) est = 1048576;
                        L->pts = (Pt2D *)malloc((size_t)est * sizeof(Pt2D));
                        L->pts_cap = est;
                    }
                    gp->in_region = 1; gp->reg_contours_len = 0;
                    gp->cur_is_poly = 1; gp->cur_pt_start = L->pts_len;
                    gp->cur_seg_start = L->segs_len; gp->has_contour_start = 0;
                }
                else if (g == 37) gp_flush_region(gp);
                else if (g == 70) { gp->unit_scale = 25.4; if (!gp->unit_set) { gp->L->is_inch = 1; gp->unit_set = 1; } gp_update_muls(gp); }
                else if (g == 71) { gp->unit_scale = 1.0; if (!gp->unit_set) { gp->L->is_inch = 0; gp->unit_set = 1; } gp_update_muls(gp); }
                else if (g == 74) gp->quad_mode = 74;
                else if (g == 75) gp->quad_mode = 75;
                else if (g == 90) gp->incremental = 0;
                else if (g == 91) gp->incremental = 1;
            } else if (ltr == 'M') {
                int mv = 0;
                while (p < end && (unsigned)(*p - '0') < 10u) { mv = mv * 10 + (*p - '0'); p++; }
                m_code = mv;
            } else if (ltr == 'N') {
                while (p < end && (unsigned)(*p - '0') < 10u) p++;
            }
        }

        int op_d = -1;
        if (d_code >= 10) {
            gp->cur_ap = gp_get_ap(gp, d_code);
        } else if (d_code == 1 || d_code == 2 || d_code == 3) {
            op_d = d_code;
            gp->modal_d = d_code;
        }

        int has_coords = has_x | has_y | has_i | has_j;
        if (op_d < 0 && has_coords) op_d = gp->modal_d;

        if (op_d >= 0) {
            double nx = has_x ? (gp->incremental ? gp->cur_x + vx : vx) : gp->cur_x;
            double ny = has_y ? (gp->incremental ? gp->cur_y + vy : vy) : gp->cur_y;
            double iv = has_i ? vi : 0.0;
            double jv = has_j ? vj : 0.0;

            if (gp->in_region) {
                if (op_d == 2) {
                    gp_close_contour(gp);
                    gp->cur_x = nx; gp->cur_y = ny;
                    gp->has_contour_start = 1; gp->cstart_x = nx; gp->cstart_y = ny;
                    gp_push_pt(gp, nx, ny);
                } else if (op_d == 1) {
                    if (!gp->has_contour_start) {
                        gp->has_contour_start = 1; gp->cstart_x = gp->cur_x; gp->cstart_y = gp->cur_y;
                        if (gp->cur_is_poly) gp_push_pt(gp, gp->cur_x, gp->cur_y);
                    }
                    if (__builtin_expect(gp->interp == 1, 1)) {
                        if (fabs(nx - gp->cur_x) > 1e-12 || fabs(ny - gp->cur_y) > 1e-12) {
                            if (__builtin_expect(gp->cur_is_poly, 1)) {
                                gp_push_pt(gp, nx, ny);
                            } else {
                                ContourSeg sg = {0, 0, gp->cur_x, gp->cur_y, nx, ny, 0, 0, 0};
                                gp_push_seg(gp, &sg);
                            }
                        }
                    } else {
                        if (gp->cur_is_poly) gp_promote_contour_to_segs(gp);
                        int cw = (gp->interp == 2), full = 0;
                        double cx, cy, r;
                        if (gp->quad_mode == 74) solve_g74_c(gp->cur_x, gp->cur_y, nx, ny, iv, jv, cw, &cx, &cy, &r, &full);
                        else solve_g75_c(gp->cur_x, gp->cur_y, nx, ny, iv, jv, &cx, &cy, &r, &full);
                        if (r > 1e-12 && (full || hypot(nx - gp->cur_x, ny - gp->cur_y) > 1e-12)) {
                            uint8_t fl = (uint8_t)((cw ? ARC_CW : 0) | (full ? ARC_FULL : 0));
                            ContourSeg sg = {1, fl, gp->cur_x, gp->cur_y, nx, ny, cx, cy, r};
                            gp_push_seg(gp, &sg);
                        }
                    }
                    gp->cur_x = nx; gp->cur_y = ny;
                } else {
                    gp->cur_x = nx; gp->cur_y = ny;
                }
            } else {
                if (op_d == 2) {
                    gp->cur_x = nx; gp->cur_y = ny;
                } else if (op_d == 1) {
                    FastAperture *ap = gp->cur_ap;
                    if (gp->interp == 1) {
                        if (ap) {
                            if (ap->kind == AP_CIRCLE) {
                                double diam = ap->p1;
                                if (diam > 0.0 && (!gp->L->has_min_trace || diam < gp->L->min_trace_width_mm)) {
                                    gp->L->has_min_trace = 1; gp->L->min_trace_width_mm = diam;
                                }
                                if (fabs(nx - gp->cur_x) <= 1e-12 && fabs(ny - gp->cur_y) <= 1e-12) {
                                    FastOp op = {OP_CIRCLE, gp->polarity, 0, 0, 0, 0, nx, ny, diam, 0, 0, 0, 0, 0};
                                    gp_emit_raw(gp, &op);
                                } else {
                                    FastOp op = {OP_LINE, gp->polarity, 0, 0, 0, 0, gp->cur_x, gp->cur_y, nx, ny, diam, 0, 0, 0};
                                    gp_emit_raw(gp, &op);
                                }
                            } else if (ap->kind == AP_RECT) {
                                Pt2D rpts[6];
                                int nr = rect_stroke_pts_c(gp->cur_x, gp->cur_y, nx, ny, ap->p1, ap->p2, rpts);
                                uint32_t pi = fl_push_pts(gp->L, rpts, (uint32_t)nr);
                                FastOp op = {OP_POLYGON, gp->polarity, 0, 0, pi, (uint32_t)nr, 0, 0, 0, 0, 0, 0, 0, 0};
                                gp_emit_raw(gp, &op);
                            } else if (ap->kind == AP_OBROUND) {
                                if (fabs(ap->p1 - ap->p2) <= GF_EPS) {
                                    FastOp op = {OP_LINE, gp->polarity, 0, 0, 0, 0, gp->cur_x, gp->cur_y, nx, ny, ap->p1, 0, 0, 0};
                                    gp_emit_raw(gp, &op);
                                } else if (hypot(nx - gp->cur_x, ny - gp->cur_y) <= 1e-12) {
                                    FastOp op = {OP_OBROUND, gp->polarity, 0, 0, 0, 0, nx, ny, ap->p1, ap->p2, 0, 0, 0, 0};
                                    gp_emit_raw(gp, &op);
                                } else {
                                    ContourSeg osegs[8];
                                    int nseg = obround_stroke_segs_c(gp->cur_x, gp->cur_y, nx, ny, ap->p1, ap->p2, osegs);
                                    if (nseg > 0) {
                                        uint32_t ss = fl_push_segs(gp->L, osegs, (uint32_t)nseg);
                                        ContourSpan cs_ = {ss, (uint32_t)nseg, 0};
                                        uint32_t ci = fl_push_contours(gp->L, &cs_, 1);
                                        FastOp op = {OP_REGION, gp->polarity, 0, 0, ci, 1, 0, 0, 0, 0, 0, 0, 0, 0};
                                        gp->need_full_bbox = 1;
                                        gp_emit_raw(gp, &op);
                                    } else {
                                        double md = ap->p1 < ap->p2 ? ap->p1 : ap->p2;
                                        FastOp op = {OP_LINE, gp->polarity, 0, 0, 0, 0, gp->cur_x, gp->cur_y, nx, ny, md, 0, 0, 0};
                                        gp_emit_raw(gp, &op);
                                    }
                                }
                            } else if (ap->kind == AP_POLY) {
                                FastOp op = {OP_LINE, gp->polarity, 0, 0, 0, 0, gp->cur_x, gp->cur_y, nx, ny, ap->p1, 0, 0, 0};
                                gp_emit_raw(gp, &op);
                            } else {
                                FastOp op = {OP_LINE, gp->polarity, 0, 0, 0, 0, gp->cur_x, gp->cur_y, nx, ny, 0.1, 0, 0, 0};
                                gp_emit_raw(gp, &op);
                            }
                        }
                    } else {
                        int cw = (gp->interp == 2), full = 0;
                        double diam = (ap && (ap->kind >= AP_CIRCLE && ap->kind <= AP_POLY)) ? ap->p1 : 0.1;
                        if (diam > 0.0 && (!gp->L->has_min_trace || diam < gp->L->min_trace_width_mm)) {
                            gp->L->has_min_trace = 1; gp->L->min_trace_width_mm = diam;
                        }
                        double cx, cy, r;
                        if (gp->quad_mode == 74) solve_g74_c(gp->cur_x, gp->cur_y, nx, ny, iv, jv, cw, &cx, &cy, &r, &full);
                        else solve_g75_c(gp->cur_x, gp->cur_y, nx, ny, iv, jv, &cx, &cy, &r, &full);
                        if (r <= 1e-12 || (!full && hypot(nx - gp->cur_x, ny - gp->cur_y) <= 1e-12)) {
                            FastOp op = {OP_CIRCLE, gp->polarity, 0, 0, 0, 0, nx, ny, diam, 0, 0, 0, 0, 0};
                            gp_emit_raw(gp, &op);
                        } else {
                            uint8_t fl = (uint8_t)((cw ? ARC_CW : 0) | (full ? ARC_FULL : 0));
                            FastOp op = {OP_ARC, gp->polarity, fl, 0, 0, 0, gp->cur_x, gp->cur_y, nx, ny, cx, cy, r, diam};
                            gp_emit_raw(gp, &op);
                        }
                    }
                    gp->cur_x = nx; gp->cur_y = ny;
                } else if (op_d == 3) {
                    gp->cur_x = nx; gp->cur_y = ny;
                    gp_flash_aperture(gp, gp->cur_ap, nx, ny);
                }
            }
        }

        if (m_code == 0 || m_code == 1 || m_code == 2) {
            gp_flush_region(gp);
            gp_flush_ko_auto(gp);
            gp_flush_sr(gp);
            return;
        }
    }
}

static void parse_gerber_c(FastLayer *L, const char *buf, size_t len, const char *base_dir) {
    fl_init(L, len);
    GerberParser gp;
    memset(&gp, 0, sizeof(gp));
    gp.L = L;
    gp.base_dir = base_dir;
    gp.x_int = 2; gp.x_dec = 4; gp.y_int = 2; gp.y_dec = 4;
    gp.unit_scale = 1.0;
    gp.interp = 1; gp.quad_mode = 75; gp.modal_d = 2;
    gp.polarity = 1; gp.ap_scale = 1.0;
    gp.scale_x = 1.0; gp.scale_y = 1.0;
    gp_update_muls(&gp);
    ov_init(&gp.sr_vec, 32);

    gp_parse_buffer(&gp, buf, len);
    gp_flush_region(&gp);
    gp_flush_ko_auto(&gp);
    gp_flush_sr(&gp);

    /* Image-level legacy transforms: AS -> SF -> MI -> IR -> IO */
    Affine2D im = aff_identity();
    if (gp.axis_swap) {
        Affine2D sw = {0, 1, 1, 0, 0, 0};
        im = aff_compose(&sw, &im);
    }
    if (gp.scale_x != 1.0 || gp.scale_y != 1.0) {
        Affine2D sc = aff_scale(gp.scale_x, gp.scale_y);
        im = aff_compose(&sc, &im);
    }
    if (gp.mirror_img_x || gp.mirror_img_y) {
        Affine2D mi = aff_scale(gp.mirror_img_x ? -1.0 : 1.0, gp.mirror_img_y ? -1.0 : 1.0);
        im = aff_compose(&mi, &im);
    }
    if (gp.img_rot_deg != 0.0) {
        Affine2D ir = aff_rotation(gp.img_rot_deg);
        im = aff_compose(&ir, &im);
    }
    if (gp.img_off_x != 0.0 || gp.img_off_y != 0.0) {
        Affine2D io = aff_translation(gp.img_off_x, gp.img_off_y);
        im = aff_compose(&io, &im);
    }
    if (!aff_is_identity(&im)) {
        for (uint32_t i = 0; i < L->ops_len; i++) {
            L->ops[i] = transform_fast_op(L, &L->ops[i], &im, 0);
        }
        fl_compute_bbox(L);
    } else if (gp.need_full_bbox) {
        fl_compute_bbox(L);
    } else {
        L->has_bbox = gp.run_bb.valid;
        L->min_x = gp.run_bb.min_x; L->min_y = gp.run_bb.min_y;
        L->max_x = gp.run_bb.max_x; L->max_y = gp.run_bb.max_y;
    }

    if (gp.has_ij && L->has_bbox) {
        double tx = 0.0, ty = 0.0;
        if (gp.ij_amode == 'L') tx = -L->min_x + gp.ij_aoff;
        else if (gp.ij_amode == 'C') tx = -0.5 * (L->min_x + L->max_x) + gp.ij_aoff;
        else if (gp.ij_aoff != 0.0) tx = -L->min_x + gp.ij_aoff;
        if (gp.ij_bmode == 'L') ty = -L->min_y + gp.ij_boff;
        else if (gp.ij_bmode == 'C') ty = -0.5 * (L->min_y + L->max_y) + gp.ij_boff;
        else if (gp.ij_boff != 0.0) ty = -L->min_y + gp.ij_boff;
        if (fabs(tx) > GF_EPS || fabs(ty) > GF_EPS) {
            Affine2D jm = aff_translation(tx, ty);
            for (uint32_t i = 0; i < L->ops_len; i++) {
                L->ops[i] = transform_fast_op(L, &L->ops[i], &jm, 0);
            }
            fl_compute_bbox(L);
        }
    }

    /* Cleanup parser state */
    for (int i = 0; i < 1024; i++) ap_free(gp.ap_fast[i]);
    for (uint32_t i = 0; i < gp.ap_extra_len; i++) ap_free(gp.ap_extra[i]);
    free(gp.ap_extra);
    for (uint32_t i = 0; i < gp.macros_len; i++) {
        free(gp.macros[i].name); free(gp.macros[i].body);
    }
    free(gp.macros);
    free(gp.reg_contours);
    for (uint32_t i = 0; i < gp.blk_len; i++) ov_free(&gp.blk_stack[i].vec);
    free(gp.blk_stack);
    ov_free(&gp.sr_vec);
}

#endif
