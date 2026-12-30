/* Blazing-fast C11 Excellon NC Drill parser */
#ifndef GERBER_FAST_EXCELLON_H
#define GERBER_FAST_EXCELLON_H

#include "_fast_core.h"
#include "_fast_gerber.h"

typedef struct {
    int id;
    char raw_diam[64];
    double diam_mm;
} ExcTool;

static inline int exc_find_tool(const ExcTool *tools, int ntools, int tid) {
    for (int i = 0; i < ntools; i++) {
        if (tools[i].id == tid) return i;
    }
    return -1;
}

static inline double exc_parse_coord(const char *s, const char *e,
                                     int int_dig, int dec_dig,
                                     int is_lz, double unit_scale) {
    while (s < e && (*s == ' ' || *s == '\t')) s++;
    while (e > s && (e[-1] == ' ' || e[-1] == '\t')) e--;
    if (s >= e) return 0.0;
    const char *dot = (const char *)memchr(s, '.', (size_t)(e - s));
    if (dot) return parse_double_slice(s, e) * unit_scale;

    int neg = 0;
    if (*s == '-') { neg = 1; s++; } else if (*s == '+') { s++; }
    size_t nd = (size_t)(e - s);
    if (nd == 0) return 0.0;
    int dec = dec_dig < 15 ? dec_dig : 15;
    if (is_lz) {
        int total = int_dig + dec_dig;
        if ((int)nd <= total) {
            double v = parse_double_slice(s, e);
            int pad = total - (int)nd;
            if (pad > 0 && pad < 16) v *= GF_POW10[pad];
            return (neg ? -v : v) * GF_INV_POW10[dec] * unit_scale;
        }
        /* Extra digits beyond total width (e.g., 31-digit numbers) */
        double hi = parse_double_slice(s, s + total);
        double lo = 0.0;
        double frac = 0.1;
        for (const char *q = s + total; q < e && frac > 1e-16; q++) {
            if ((unsigned)(*q - '0') < 10u) { lo += (*q - '0') * frac; frac *= 0.1; }
        }
        return (neg ? -(hi + lo) : (hi + lo)) * GF_INV_POW10[dec] * unit_scale;
    }
    double v = parse_double_slice(s, e);
    return (neg ? -v : v) * GF_INV_POW10[dec] * unit_scale;
}

static inline void exc_solve_arc_radius(double x1, double y1, double x2, double y2,
                                        double radius, int cw,
                                        double *ocx, double *ocy, double *orad) {
    double dx = x2 - x1, dy = y2 - y1, dist = hypot(dx, dy);
    double r = fabs(radius);
    if (dist <= 1e-12) { *ocx = x1; *ocy = y1; *orad = r; return; }
    double half = 0.5 * dist;
    if (r < half) r = half;
    double h = sqrt(fmax(0.0, r * r - half * half));
    double mx = 0.5 * (x1 + x2), my = 0.5 * (y1 + y2);
    double ux = -dy / dist, uy = dx / dist;
    double side = cw ? -1.0 : 1.0;
    if (radius < 0.0) side = -side;
    *ocx = mx + side * h * ux;
    *ocy = my + side * h * uy;
    *orad = r;
}

static inline int str_icase_find(const char *hay, size_t hlen, const char *needle) {
    size_t nlen = strlen(needle);
    if (nlen == 0 || nlen > hlen) return -1;
    for (size_t i = 0; i + nlen <= hlen; i++) {
        size_t j = 0;
        for (; j < nlen; j++) {
            char a = hay[i + j], b = needle[j];
            if (a >= 'A' && a <= 'Z') a += 32;
            if (b >= 'A' && b <= 'Z') b += 32;
            if (a != b) break;
        }
        if (j == nlen) return (int)i;
    }
    return -1;
}

typedef struct {
    char *s;
    size_t len;
} CleanLine;

static void parse_excellon_c(FastLayer *L, const char *buf, size_t len,
                             int has_ref_bb, double rbx0, double rby0, double rbx1, double rby1) {
    fl_init(L, len);

    double unit_scale = 25.4;
    int int_dig = 2, dec_dig = 4;
    int fmt_explicit = 0;
    int is_lz = 0, zero_explicit = 0;
    int incremental = 0;
    int uses_m15_m16 = 0;

    /* Pass 1: clean lines, extract comment format hints */
    uint32_t lines_cap = 256, lines_len = 0;
    CleanLine *lines = (CleanLine *)malloc((size_t)lines_cap * sizeof(CleanLine));
    char *arena = (char *)malloc(len + 16);
    size_t arena_pos = 0;

    const char *p = buf, *end = buf + len;
    int ln_idx = 0;
    while (p < end) {
        const char *nl = (const char *)memchr(p, '\n', (size_t)(end - p));
        const char *le = nl ? nl : end;
        const char *ls = p;
        p = nl ? (nl + 1) : end;
        if (le > ls && le[-1] == '\r') le--;

        const char *semi = (const char *)memchr(ls, ';', (size_t)(le - ls));
        if (semi) {
            if (ln_idx < 80) {
                const char *cs = semi + 1;
                size_t clen = (size_t)(le - cs);
                int idx_ff = str_icase_find(cs, clen, "file_format");
                if (idx_ff >= 0) {
                    const char *q = cs + idx_ff + 11;
                    while (q < le && (*q == ' ' || *q == '=')) q++;
                    if (q + 2 < le && (unsigned)(q[0] - '0') < 10u) {
                        int d1 = q[0] - '0'; q++;
                        while (q < le && (*q == ' ' || *q == ':')) q++;
                        if (q < le && (unsigned)(q[0] - '0') < 10u) {
                            int_dig = d1; dec_dig = q[0] - '0'; fmt_explicit = 1;
                        }
                    }
                }
                int idx_kf = str_icase_find(cs, clen, "format={");
                if (idx_kf >= 0) {
                    const char *q = cs + idx_kf + 8;
                    const char *rb = (const char *)memchr(q, '}', (size_t)(le - q));
                    size_t ilen = rb ? (size_t)(rb - q) : (size_t)(le - q);
                    if (str_icase_find(q, ilen, "metric") >= 0) { unit_scale = 1.0; L->is_inch = 0; }
                    else if (str_icase_find(q, ilen, "inch") >= 0) { unit_scale = 25.4; L->is_inch = 1; }
                    for (size_t k = 0; k + 2 < ilen; k++) {
                        if ((unsigned)(q[k] - '0') < 10u && q[k + 1] == ':' && (unsigned)(q[k + 2] - '0') < 10u) {
                            int_dig = q[k] - '0'; dec_dig = q[k + 2] - '0'; fmt_explicit = 1; break;
                        }
                    }
                    if (str_icase_find(q, ilen, "keep_zeros") >= 0 || str_icase_find(q, ilen, "suppress_leading") >= 0) {
                        is_lz = 0; zero_explicit = 1;
                    } else if (str_icase_find(q, ilen, "suppress_trailing") >= 0) {
                        is_lz = 1; zero_explicit = 1;
                    }
                }
                if (!fmt_explicit) {
                    int idx_hf = str_icase_find(cs, clen, "format");
                    if (idx_hf >= 0) {
                        const char *q = cs + idx_hf + 6;
                        while (q < le && (*q == ' ' || *q == ':')) q++;
                        if (q + 2 < le && (unsigned)(q[0] - '0') < 10u && q[1] == '.' && (unsigned)(q[2] - '0') < 10u) {
                            int_dig = q[0] - '0'; dec_dig = q[2] - '0'; fmt_explicit = 1;
                        }
                    }
                }
            }
            le = semi;
        }
        ln_idx++;

        /* Uppercase + strip spaces into arena */
        char *dst = arena + arena_pos;
        size_t dlen = 0;
        for (const char *q = ls; q < le; q++) {
            char c = *q;
            if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
            if (c >= 'a' && c <= 'z') c -= 32;
            dst[dlen++] = c;
        }
        if (dlen == 0) continue;
        dst[dlen] = '\0';
        arena_pos += dlen + 1;
        if (dlen == 3 && dst[0] == 'M' && dst[1] == '1' && (dst[2] == '5' || dst[2] == '6' || dst[2] == '7'))
            uses_m15_m16 = 1;
        if (lines_len == lines_cap) {
            lines_cap *= 2;
            lines = (CleanLine *)realloc(lines, (size_t)lines_cap * sizeof(CleanLine));
        }
        lines[lines_len].s = dst;
        lines[lines_len].len = dlen;
        lines_len++;
    }

    /* Auto-LZ leading-zero heuristic when TZ/LZ not explicitly stated */
    int pre_ze = zero_explicit;
    for (uint32_t i = 0; i < lines_len && i < 100; i++) {
        const char *u = lines[i].s;
        if (strncmp(u, "METRIC", 6) == 0 || strncmp(u, "INCH", 4) == 0) {
            if (strstr(u, "TZ") || strstr(u, "LZ")) pre_ze = 1;
        }
    }
    if (!pre_ze) {
        int has_lz_zero = 0;
        uint32_t len_mask = 0;
        for (uint32_t i = 0; i < lines_len; i++) {
            const char *u = lines[i].s;
            if (u[0] == 'X' || u[0] == 'Y' || u[0] == 'G') {
                const char *q = u;
                while (*q) {
                    if (*q == 'X' || *q == 'Y') {
                        q++;
                        if (*q == '+' || *q == '-') q++;
                        const char *ds = q;
                        int has_dot = 0;
                        while ((unsigned)(*q - '0') < 10u || *q == '.') {
                            if (*q == '.') has_dot = 1;
                            q++;
                        }
                        size_t dlen = (size_t)(q - ds);
                        if (!has_dot && dlen >= 2) {
                            if (dlen < 30) len_mask |= (1u << dlen);
                            if (ds[0] == '0') has_lz_zero = 1;
                        }
                    } else q++;
                }
            }
        }
        /* Check if >= 2 distinct coordinate lengths exist */
        if (has_lz_zero && (len_mask & (len_mask - 1u)) != 0) {
            is_lz = 1; zero_explicit = 1;
        }
    }

    ExcTool tools[256];
    int ntools = 0;

    #define FIND_TOOL(TID) exc_find_tool(tools, ntools, (TID))
    #define REBUILD_TOOLS() do { \
        L->drill_diams_len = 0; \
        for (int _ti = 0; _ti < ntools; _ti++) { \
            const char *_rd = tools[_ti].raw_diam; \
            size_t _rl = strlen(_rd); \
            double _dm = strchr(_rd, '.') ? (parse_double_slice(_rd, _rd + _rl) * unit_scale) \
                                          : exc_parse_coord(_rd, _rd + _rl, int_dig, dec_dig, is_lz, unit_scale); \
            tools[_ti].diam_mm = _dm; \
            if (_dm > 0.0) fl_add_drill_diam(L, _dm); \
        } \
    } while (0)

    int in_header = 0;
    int cur_tool_id = -1;
    double raw_cx = 0.0, raw_cy = 0.0, cur_x = 0.0, cur_y = 0.0;
    int has_pos = 0;
    double orig_x = 0.0, orig_y = 0.0;
    int swap_xy = 0, mirror_x = 0, mirror_y = 0;
    int routing = 0, route_down = 0, route_mode = 1;
    int rec_pat = 0;
    OpVec pat_ops; ov_init(&pat_ops, 32);

    #define APPLY_AX(RX, RY, OX, OY) do { \
        double _ax = (RX), _ay = (RY); \
        if (swap_xy) { double _t = _ax; _ax = _ay; _ay = _t; } \
        if (mirror_x) _ax = -_ax; \
        if (mirror_y) _ay = -_ay; \
        (OX) = _ax + orig_x; (OY) = _ay + orig_y; \
    } while (0)

    #define EMIT_DRILL(OP) do { \
        FastOp _op = (OP); \
        if (rec_pat) ov_push(&pat_ops, &_op); \
        fl_push_op(L, &_op); \
    } while (0)

    for (uint32_t i = 0; i < lines_len; i++) {
        const char *u = lines[i].s;
        size_t ul = lines[i].len;

        if (ul == 3 && memcmp(u, "M48", 3) == 0) { in_header = 1; continue; }
        if ((ul == 1 && u[0] == '%') || (ul == 3 && memcmp(u, "M95", 3) == 0)) { in_header = 0; continue; }
        if (ul == 3 && (memcmp(u, "M30", 3) == 0 || memcmp(u, "M00", 3) == 0)) break;

        if (strncmp(u, "METRIC", 6) == 0 || (ul == 3 && memcmp(u, "M71", 3) == 0)) {
            unit_scale = 1.0; L->is_inch = 0;
            if (!fmt_explicit) { int_dig = 3; dec_dig = 3; }
            if (strstr(u, "TZ")) { is_lz = 0; zero_explicit = 1; }
            else if (strstr(u, "LZ")) { is_lz = 1; zero_explicit = 1; }
            const char *dot = strchr(u, '.');
            if (dot && dot > u && dot[-1] == '0' && dot[1] == '0') {
                int z1 = 0, z2 = 0;
                const char *a = dot - 1; while (a >= u && *a == '0') { z1++; a--; }
                const char *b = dot + 1; while (*b == '0') { z2++; b++; }
                int_dig = z1; dec_dig = z2; fmt_explicit = 1;
            }
            if (ntools > 0) REBUILD_TOOLS();
            continue;
        }
        if (strncmp(u, "INCH", 4) == 0 || (ul == 3 && memcmp(u, "M72", 3) == 0)) {
            unit_scale = 25.4; L->is_inch = 1;
            if (!fmt_explicit) { int_dig = 2; dec_dig = 4; }
            if (strstr(u, "TZ")) { is_lz = 0; zero_explicit = 1; }
            else if (strstr(u, "LZ")) { is_lz = 1; zero_explicit = 1; }
            const char *dot = strchr(u, '.');
            if (dot && dot > u && dot[-1] == '0' && dot[1] == '0') {
                int z1 = 0, z2 = 0;
                const char *a = dot - 1; while (a >= u && *a == '0') { z1++; a--; }
                const char *b = dot + 1; while (*b == '0') { z2++; b++; }
                int_dig = z1; dec_dig = z2; fmt_explicit = 1;
            }
            if (ntools > 0) REBUILD_TOOLS();
            continue;
        }
        if (strncmp(u, "FMAT", 4) == 0) continue;
        if (strcmp(u, "ICI,ON") == 0 || strcmp(u, "G91") == 0) { incremental = 1; continue; }
        if (strcmp(u, "ICI,OFF") == 0 || strcmp(u, "G90") == 0) { incremental = 0; continue; }
        if (strcmp(u, "G71") == 0) { unit_scale = 1.0; L->is_inch = 0; if (ntools > 0) REBUILD_TOOLS(); continue; }
        if (strcmp(u, "G72") == 0) { unit_scale = 25.4; L->is_inch = 1; if (ntools > 0) REBUILD_TOOLS(); continue; }
        if (strncmp(u, "G93", 3) == 0) {
            orig_x = 0.0; orig_y = 0.0;
            const char *q = u + 3;
            while (*q) {
                char c = *q++;
                const char *vs = q;
                while (*q && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
                if (c == 'X') orig_x = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale);
                else if (c == 'Y') orig_y = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale);
            }
            continue;
        }

        /* Tool definition T<id>[F/S/H/B/Z...]C<diam> */
        if (u[0] == 'T' && (unsigned)(u[1] - '0') < 10u) {
            const char *q = u + 1;
            int tid = 0;
            while ((unsigned)(*q - '0') < 10u) { tid = tid * 10 + (*q - '0'); q++; }
            const char *q2 = q;
            while (*q2 == 'F' || *q2 == 'S' || *q2 == 'H' || *q2 == 'B' || *q2 == 'Z') {
                q2++;
                while (*q2 == '+' || *q2 == '-' || *q2 == '.' || (unsigned)(*q2 - '0') < 10u) q2++;
            }
            if (*q2 == 'C' && (q2[1] == '+' || q2[1] == '-' || q2[1] == '.' || (unsigned)(q2[1] - '0') < 10u)) {
                const char *ds = q2 + 1;
                const char *de = ds;
                while (*de == '+' || *de == '-' || *de == '.' || (unsigned)(*de - '0') < 10u) de++;
                size_t dlen = (size_t)(de - ds);
                if (dlen > 63) dlen = 63;
                int ti = FIND_TOOL(tid);
                if (ti < 0 && ntools < 256) ti = ntools++;
                if (ti >= 0) {
                    tools[ti].id = tid;
                    memcpy(tools[ti].raw_diam, ds, dlen);
                    tools[ti].raw_diam[dlen] = '\0';
                    double dm = memchr(ds, '.', dlen) ? (parse_double_slice(ds, de) * unit_scale)
                                                      : exc_parse_coord(ds, de, int_dig, dec_dig, is_lz, unit_scale);
                    tools[ti].diam_mm = dm;
                    if (dm > 0.0) fl_add_drill_diam(L, dm);
                }
                if (!in_header) cur_tool_id = tid;
                continue;
            }
        }

        if (in_header) {
            int is_body = (u[0] == 'X' || u[0] == 'Y' || u[0] == 'R' ||
                           strncmp(u, "G00", 3) == 0 || strncmp(u, "G01", 3) == 0 ||
                           strncmp(u, "G02", 3) == 0 || strncmp(u, "G03", 3) == 0 ||
                           strncmp(u, "G05", 3) == 0 || strncmp(u, "G5", 2) == 0 ||
                           strncmp(u, "G32", 3) == 0 || strncmp(u, "G33", 3) == 0 ||
                           strncmp(u, "G87", 3) == 0 || strstr(u, "G85") != NULL ||
                           strcmp(u, "M15") == 0 || strcmp(u, "M16") == 0 || strcmp(u, "M17") == 0 ||
                           strcmp(u, "M25") == 0);
            if (!is_body && u[0] == 'T' && (unsigned)(u[1] - '0') < 10u) {
                const char *q = u + 1; while ((unsigned)(*q - '0') < 10u) q++;
                if (*q == '\0') is_body = 1;
            }
            if (!is_body) continue;
            in_header = 0;
        }

        if (strcmp(u, "M70") == 0) { swap_xy = !swap_xy; continue; }
        if (strcmp(u, "M80") == 0) { mirror_x = !mirror_x; continue; }
        if (strcmp(u, "M90") == 0) { mirror_y = !mirror_y; continue; }
        if (strcmp(u, "M25") == 0) { rec_pat = 1; pat_ops.len = 0; continue; }
        if (strcmp(u, "M01") == 0) { rec_pat = 0; continue; }
        if (strcmp(u, "M08") == 0) continue;
        if (strncmp(u, "M02", 3) == 0) {
            if (ul > 3 && pat_ops.len > 0) {
                double ox = 0.0, oy = 0.0;
                const char *q = u + 3;
                while (*q) {
                    char c = *q++;
                    const char *vs = q;
                    while (*q && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
                    if (c == 'X') ox = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale);
                    else if (c == 'Y') oy = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale);
                }
                Affine2D pm = aff_translation(ox, oy);
                for (uint32_t k = 0; k < pat_ops.len; k++) {
                    FastOp tp = transform_fast_op(L, &pat_ops.ops[k], &pm, 0);
                    fl_push_op(L, &tp);
                }
            }
            continue;
        }
        if (strcmp(u, "M15") == 0) { route_down = 1; continue; }
        if (strcmp(u, "M16") == 0 || strcmp(u, "M17") == 0) { route_down = 0; continue; }
        if (strcmp(u, "G05") == 0 || strcmp(u, "G5") == 0) { routing = 0; route_down = 0; continue; }
        if (strcmp(u, "G40") == 0 || strcmp(u, "G41") == 0 || strcmp(u, "G42") == 0) continue;

        /* Tool select T<id> (possibly followed by another command) */
        if (u[0] == 'T' && (unsigned)(u[1] - '0') < 10u) {
            const char *q = u + 1;
            int tid = 0;
            while ((unsigned)(*q - '0') < 10u) { tid = tid * 10 + (*q - '0'); q++; }
            cur_tool_id = (tid == 0) ? -1 : tid;
            if (*q == '\0') continue;
            u = q; ul = strlen(u);
        }

        double diam = 0.0;
        if (cur_tool_id >= 0) {
            int ti = FIND_TOOL(cur_tool_id);
            if (ti >= 0) diam = tools[ti].diam_mm;
        }

        /* Repeat command R<count>[X<dx>][Y<dy>] */
        if (u[0] == 'R' && (unsigned)(u[1] - '0') < 10u) {
            int count = 0; double dx = 0.0, dy = 0.0;
            const char *q = u;
            while (*q) {
                char c = *q++;
                const char *vs = q;
                while (*q && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
                if (c == 'R') count = (int)llround(parse_double_slice(vs, q));
                else if (c == 'X') dx = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale);
                else if (c == 'Y') dy = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale);
            }
            if (diam > GF_EPS && count > 0 && has_pos) {
                for (int r = 0; r < count; r++) {
                    raw_cx += dx; raw_cy += dy;
                    APPLY_AX(raw_cx, raw_cy, cur_x, cur_y);
                    FastOp op = {OP_CIRCLE, 1, 0, 0, 0, 0, cur_x, cur_y, diam, 0, 0, 0, 0, 0};
                    EMIT_DRILL(op);
                }
            }
            continue;
        }

        /* Drilled/routed slot G85 / G87 */
        const char *gslot = strstr(u, "G85");
        if (!gslot) gslot = strstr(u, "G87");
        if (gslot) {
            /* Left side */
            if (gslot > u) {
                const char *q = u;
                while (q < gslot) {
                    char c = *q++;
                    const char *vs = q;
                    while (q < gslot && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
                    if (c == 'X') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); raw_cx = incremental ? raw_cx + v : v; }
                    else if (c == 'Y') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); raw_cy = incremental ? raw_cy + v : v; }
                }
                APPLY_AX(raw_cx, raw_cy, cur_x, cur_y);
            }
            double sx = cur_x, sy = cur_y;
            const char *q = gslot + 3;
            while (*q) {
                char c = *q++;
                const char *vs = q;
                while (*q && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
                if (c == 'X') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); raw_cx = incremental ? raw_cx + v : v; }
                else if (c == 'Y') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); raw_cy = incremental ? raw_cy + v : v; }
            }
            double ex, ey; APPLY_AX(raw_cx, raw_cy, ex, ey);
            cur_x = ex; cur_y = ey; has_pos = 1;
            if (diam > GF_EPS) {
                if (hypot(ex - sx, ey - sy) <= GF_EPS) {
                    FastOp op = {OP_CIRCLE, 1, 0, 0, 0, 0, sx, sy, diam, 0, 0, 0, 0, 0};
                    EMIT_DRILL(op);
                } else {
                    FastOp op = {OP_LINE, 1, 0, 0, 0, 0, sx, sy, ex, ey, diam, 0, 0, 0};
                    EMIT_DRILL(op);
                }
            }
            continue;
        }

        /* Routed circle G32 / G33 */
        if (strncmp(u, "G32", 3) == 0 || strncmp(u, "G33", 3) == 0) {
            int cw = (u[2] == '2');
            double sx = cur_x, sy = cur_y;
            double rnx = raw_cx, rny = raw_cy;
            const char *q = u + 3;
            while (*q) {
                char c = *q++;
                const char *vs = q;
                while (*q && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
                if (c == 'X') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); rnx = incremental ? rnx + v : v; }
                else if (c == 'Y') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); rny = incremental ? rny + v : v; }
            }
            double cx, cy; APPLY_AX(rnx, rny, cx, cy);
            double r = hypot(cx - sx, cy - sy);
            if (diam > GF_EPS && r > GF_EPS) {
                uint8_t fl = (uint8_t)((cw ? ARC_CW : 0) | ARC_FULL);
                FastOp op = {OP_ARC, 1, fl, 0, 0, 0, sx, sy, sx, sy, cx, cy, r, diam};
                EMIT_DRILL(op);
            }
            raw_cx = rnx; raw_cy = rny; cur_x = cx; cur_y = cy; has_pos = 1;
            continue;
        }

        /* Routing mode G00 / G01 / G02 / G03 / G05 */
        if (u[0] == 'G') {
            const char *q = u + 1;
            int g = 0;
            while ((unsigned)(*q - '0') < 10u) { g = g * 10 + (*q - '0'); q++; }
            if (g == 5) { routing = 0; route_down = 0; u = q; }
            else if (g == 0) {
                routing = 1; route_down = 0;
                int got = 0;
                while (*q) {
                    char c = *q++;
                    const char *vs = q;
                    while (*q && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
                    if (c == 'X') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); raw_cx = incremental ? raw_cx + v : v; got = 1; }
                    else if (c == 'Y') { double v = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); raw_cy = incremental ? raw_cy + v : v; got = 1; }
                }
                if (got) { APPLY_AX(raw_cx, raw_cy, cur_x, cur_y); has_pos = 1; }
                continue;
            } else if (g == 1 || g == 2 || g == 3) {
                routing = 1; route_mode = g;
                if (!uses_m15_m16) route_down = 1;
                u = q;
                if (*u == '\0') continue;
            }
        }

        /* Coordinate hit or routed move */
        int hx = 0, hy = 0, hi = 0, hj = 0, ha = 0;
        double vx = 0, vy = 0, vi = 0, vj = 0, va = 0;
        const char *q = u;
        while (*q) {
            char c = *q++;
            const char *vs = q;
            while (*q && (*q == '+' || *q == '-' || *q == '.' || (unsigned)(*q - '0') < 10u)) q++;
            if (q > vs) {
                if (c == 'X') { vx = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); hx = 1; }
                else if (c == 'Y') { vy = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); hy = 1; }
                else if (c == 'I') { vi = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); hi = 1; }
                else if (c == 'J') { vj = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); hj = 1; }
                else if (c == 'A') { va = exc_parse_coord(vs, q, int_dig, dec_dig, is_lz, unit_scale); ha = 1; }
            }
        }
        if (!(hx | hy | hi | hj)) continue;

        double rnx = hx ? (incremental ? raw_cx + vx : vx) : raw_cx;
        double rny = hy ? (incremental ? raw_cy + vy : vy) : raw_cy;
        double nx, ny; APPLY_AX(rnx, rny, nx, ny);

        int is_canned_start = 0;
        if (i + 1 < lines_len) {
            const char *nu = lines[i + 1].s;
            if (strncmp(nu, "G32", 3) == 0 || strncmp(nu, "G33", 3) == 0 || strncmp(nu, "G87", 3) == 0)
                is_canned_start = 1;
        }

        if (routing) {
            if (route_down && diam > GF_EPS && has_pos) {
                if (route_mode == 1) {
                    if (hypot(nx - cur_x, ny - cur_y) <= GF_EPS) {
                        FastOp op = {OP_CIRCLE, 1, 0, 0, 0, 0, nx, ny, diam, 0, 0, 0, 0, 0};
                        EMIT_DRILL(op);
                    } else {
                        FastOp op = {OP_LINE, 1, 0, 0, 0, 0, cur_x, cur_y, nx, ny, diam, 0, 0, 0};
                        EMIT_DRILL(op);
                    }
                } else {
                    int cw = (route_mode == 2), full = 0;
                    double cx, cy, r;
                    if (ha) exc_solve_arc_radius(cur_x, cur_y, nx, ny, va, cw, &cx, &cy, &r);
                    else solve_g75_c(cur_x, cur_y, nx, ny, hi ? vi : 0.0, hj ? vj : 0.0, &cx, &cy, &r, &full);
                    if (r > GF_EPS) {
                        uint8_t fl = (uint8_t)((cw ? ARC_CW : 0) | (full ? ARC_FULL : 0));
                        FastOp op = {OP_ARC, 1, fl, 0, 0, 0, cur_x, cur_y, nx, ny, cx, cy, r, diam};
                        EMIT_DRILL(op);
                    }
                }
            }
            raw_cx = rnx; raw_cy = rny; cur_x = nx; cur_y = ny; has_pos = 1;
        } else {
            raw_cx = rnx; raw_cy = rny; cur_x = nx; cur_y = ny; has_pos = 1;
            if (diam > GF_EPS && !is_canned_start) {
                FastOp op = {OP_CIRCLE, 1, 0, 0, 0, 0, cur_x, cur_y, diam, 0, 0, 0, 0, 0};
                EMIT_DRILL(op);
            }
        }
    }

    #undef FIND_TOOL
    #undef REBUILD_TOOLS
    #undef APPLY_AX
    #undef EMIT_DRILL

    ov_free(&pat_ops);
    free(lines);
    free(arena);

    fl_compute_bbox(L);

    /* Optional 10x format disambiguation against board outline reference_bbox */
    if (L->has_bbox && has_ref_bb && !fmt_explicit && L->ops_len > 0) {
        double rw = fmax(1e-6, rbx1 - rbx0), rh = fmax(1e-6, rby1 - rby0);
        double cw = fmax(1e-6, L->max_x - L->min_x), ch = fmax(1e-6, L->max_y - L->min_y);
        int outside = (L->max_x < rbx0 - rw || L->min_x > rbx1 + rw ||
                       L->max_y < rby0 - rh || L->min_y > rby1 + rh ||
                       cw > 5.0 * rw || ch > 5.0 * rh);
        if (outside) {
            const double factors[4] = {0.1, 10.0, 0.01, 100.0};
            for (int fi = 0; fi < 4; fi++) {
                double f = factors[fi];
                if (L->min_x * f >= rbx0 - 0.5 * rw && L->max_x * f <= rbx1 + 0.5 * rw &&
                    L->min_y * f >= rby0 - 0.5 * rh && L->max_y * f <= rby1 + 0.5 * rh) {
                    for (uint32_t i = 0; i < L->ops_len; i++) {
                        FastOp *op = &L->ops[i];
                        if (op->kind == OP_CIRCLE) { op->d0 *= f; op->d1 *= f; }
                        else if (op->kind == OP_LINE) { op->d0 *= f; op->d1 *= f; op->d2 *= f; op->d3 *= f; }
                        else if (op->kind == OP_ARC) { op->d0 *= f; op->d1 *= f; op->d2 *= f; op->d3 *= f; op->d4 *= f; op->d5 *= f; op->d6 *= f; }
                    }
                    fl_compute_bbox(L);
                    break;
                }
            }
        }
    }
}

#endif
