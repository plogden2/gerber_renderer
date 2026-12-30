/* CPython C11 native extension module: gerber_renderer._fast */
#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include "_fast_core.h"
#include "_fast_gerber.h"
#include "_fast_excellon.h"
#include "_fast_svg.h"

typedef struct {
    PyObject_HEAD
    FastLayer layer;
    PyObject *cached_ops;
    PyObject *cached_masked_macros;
    PyObject *cached_attrs;
} NativeLayerObject;

static PyTypeObject NativeLayerType;

static void NativeLayer_dealloc(NativeLayerObject *self) {
    Py_XDECREF(self->cached_ops);
    Py_XDECREF(self->cached_masked_macros);
    Py_XDECREF(self->cached_attrs);
    fl_free(&self->layer);
    Py_TYPE(self)->tp_free((PyObject *)self);
}

static PyObject *fast_op_to_py(const FastLayer *L, const FastOp *op) {
    switch (op->kind) {
        case OP_LINE:
            return Py_BuildValue("(sdddddi)", "line", op->d0, op->d1, op->d2, op->d3, op->d4, (int)op->pol);
        case OP_ARC:
            return Py_BuildValue("(sdddddddOOdi)", "arc",
                op->d0, op->d1, op->d2, op->d3, op->d4, op->d5, op->d6,
                (op->flags & ARC_CW) ? Py_True : Py_False,
                (op->flags & ARC_FULL) ? Py_True : Py_False,
                op->d7, (int)op->pol);
        case OP_CIRCLE:
            return Py_BuildValue("(sddddddi)", "circle", op->d0, op->d1, op->d2, op->d3, op->d4, op->d5, (int)op->pol);
        case OP_RECT:
            return Py_BuildValue("(sdddddddi)", "rect", op->d0, op->d1, op->d2, op->d3, op->d4, op->d5, op->d6, (int)op->pol);
        case OP_OBROUND:
            return Py_BuildValue("(sdddddddi)", "obround", op->d0, op->d1, op->d2, op->d3, op->d4, op->d5, op->d6, (int)op->pol);
        case OP_POLY:
            return Py_BuildValue("(sdddIdddi)", "poly", op->d0, op->d1, op->d2, (unsigned int)op->count, op->d3, op->d4, op->d5, (int)op->pol);
        case OP_POLYGON: {
            PyObject *pts = PyList_New(op->count);
            if (!pts) return NULL;
            const Pt2D *s = L->pts + op->idx;
            for (uint32_t k = 0; k < op->count; k++) {
                PyObject *pt = Py_BuildValue("(dd)", s[k].x, s[k].y);
                PyList_SET_ITEM(pts, k, pt);
            }
            PyObject *res = Py_BuildValue("(sNdddddi)", "polygon", pts, op->d0, op->d1, op->d2, op->d3, op->d4, (int)op->pol);
            return res;
        }
        case OP_REGION: {
            PyObject *contours = PyList_New(op->count);
            if (!contours) return NULL;
            const ContourSpan *cs = L->contours + op->idx;
            for (uint32_t ci = 0; ci < op->count; ci++) {
                uint32_t sc = cs[ci].seg_count;
                if (cs[ci].is_poly) {
                    const Pt2D *pts = L->pts + cs[ci].seg_start;
                    PyObject *clist = PyList_New(sc);
                    for (uint32_t k = 0; k < sc; k++) {
                        uint32_t kn = (k + 1 < sc) ? (k + 1) : 0;
                        PyObject *item = Py_BuildValue("(sdddd)", "L", pts[k].x, pts[k].y, pts[kn].x, pts[kn].y);
                        PyList_SET_ITEM(clist, k, item);
                    }
                    PyList_SET_ITEM(contours, ci, clist);
                } else {
                    PyObject *clist = PyList_New(sc);
                    const ContourSeg *segs = L->segs + cs[ci].seg_start;
                    for (uint32_t si = 0; si < sc; si++) {
                        const ContourSeg *sg = &segs[si];
                        PyObject *item;
                        if (!sg->is_arc) {
                            item = Py_BuildValue("(sdddd)", "L", sg->x1, sg->y1, sg->x2, sg->y2);
                        } else {
                            item = Py_BuildValue("(sdddddddOO)", "A",
                                sg->x1, sg->y1, sg->x2, sg->y2, sg->cx, sg->cy, sg->r,
                                (sg->flags & ARC_CW) ? Py_True : Py_False,
                                (sg->flags & ARC_FULL) ? Py_True : Py_False);
                        }
                        PyList_SET_ITEM(clist, si, item);
                    }
                    PyList_SET_ITEM(contours, ci, clist);
                }
            }
            return Py_BuildValue("(sNi)", "region", contours, (int)op->pol);
        }
        case OP_MACRO_MASKED:
            return Py_BuildValue("(sddddddIi)", "macro_masked",
                op->d0, op->d1, op->d2, op->d3, op->d4, op->d5, (unsigned int)op->idx, (int)op->pol);
    }
    Py_RETURN_NONE;
}

static PyObject *NL_get_bbox(NativeLayerObject *self, void *closure) {
    (void)closure;
    if (!self->layer.has_bbox) Py_RETURN_NONE;
    return Py_BuildValue("(dddd)", self->layer.min_x, self->layer.min_y, self->layer.max_x, self->layer.max_y);
}

static PyObject *NL_get_unit(NativeLayerObject *self, void *closure) {
    (void)closure;
    return PyUnicode_FromString(self->layer.is_inch ? "in" : "mm");
}

static PyObject *NL_get_image_polarity(NativeLayerObject *self, void *closure) {
    (void)closure;
    return PyLong_FromLong(self->layer.image_polarity);
}

static PyObject *NL_get_has_clear(NativeLayerObject *self, void *closure) {
    (void)closure;
    return PyBool_FromLong(self->layer.has_clear);
}

static PyObject *NL_get_op_count(NativeLayerObject *self, void *closure) {
    (void)closure;
    return PyLong_FromUnsignedLong(self->layer.ops_len);
}

static PyObject *NL_get_min_trace(NativeLayerObject *self, void *closure) {
    (void)closure;
    if (!self->layer.has_min_trace) Py_RETURN_NONE;
    return PyFloat_FromDouble(self->layer.min_trace_width_mm);
}

static PyObject *NL_get_drill_diams(NativeLayerObject *self, void *closure) {
    (void)closure;
    PyObject *lst = PyList_New(self->layer.drill_diams_len);
    if (!lst) return NULL;
    for (uint32_t i = 0; i < self->layer.drill_diams_len; i++) {
        PyList_SET_ITEM(lst, i, PyFloat_FromDouble(self->layer.drill_diams[i]));
    }
    return lst;
}

static PyObject *NL_get_attrs(NativeLayerObject *self, void *closure) {
    (void)closure;
    if (!self->cached_attrs) {
        PyObject *d = PyDict_New();
        if (!d) return NULL;
        for (uint32_t i = 0; i < self->layer.attrs_len; i++) {
            PyObject *k = PyUnicode_FromString(self->layer.attrs[i].key);
            PyObject *v = PyUnicode_FromString(self->layer.attrs[i].val);
            PyDict_SetItem(d, k, v);
            Py_DECREF(k); Py_DECREF(v);
        }
        self->cached_attrs = d;
    }
    Py_INCREF(self->cached_attrs);
    return self->cached_attrs;
}

static PyObject *NL_get_ops(NativeLayerObject *self, void *closure) {
    (void)closure;
    if (!self->cached_ops) {
        PyObject *lst = PyList_New(self->layer.ops_len);
        if (!lst) return NULL;
        for (uint32_t i = 0; i < self->layer.ops_len; i++) {
            PyObject *item = fast_op_to_py(&self->layer, &self->layer.ops[i]);
            if (!item) { Py_DECREF(lst); return NULL; }
            PyList_SET_ITEM(lst, i, item);
        }
        self->cached_ops = lst;
    }
    Py_INCREF(self->cached_ops);
    return self->cached_ops;
}

static PyObject *NL_get_masked_macros(NativeLayerObject *self, void *closure) {
    (void)closure;
    if (!self->cached_masked_macros) {
        PyObject *d = PyDict_New();
        if (!d) return NULL;
        for (uint32_t mid = 0; mid < self->layer.mmacros_len; mid++) {
            const MaskedMacroEntry *me = &self->layer.mmacros[mid];
            PyObject *bb = me->has_bbox
                ? Py_BuildValue("(dddd)", me->min_x, me->min_y, me->max_x, me->max_y)
                : (Py_INCREF(Py_None), Py_None);
            PyObject *items = PyList_New(me->op_count);
            for (uint32_t k = 0; k < me->op_count; k++) {
                const FastOp *op = &self->layer.mops[me->op_start + k];
                PyObject *pyop = fast_op_to_py(&self->layer, op);
                PyObject *pair = Py_BuildValue("(iN)", (int)op->pol, pyop);
                PyList_SET_ITEM(items, k, pair);
            }
            PyObject *val = Py_BuildValue("(NN)", bb, items);
            PyObject *key = PyLong_FromUnsignedLong(mid);
            PyDict_SetItem(d, key, val);
            Py_DECREF(key); Py_DECREF(val);
        }
        self->cached_masked_macros = d;
    }
    Py_INCREF(self->cached_masked_macros);
    return self->cached_masked_macros;
}

static PyObject *NL_compute_bbox(NativeLayerObject *self, PyObject *Py_UNUSED(ignored)) {
    fl_compute_bbox(&self->layer);
    return NL_get_bbox(self, NULL);
}

static PyGetSetDef NL_getset[] = {
    {"bbox", (getter)NL_get_bbox, NULL, NULL, NULL},
    {"unit", (getter)NL_get_unit, NULL, NULL, NULL},
    {"image_polarity", (getter)NL_get_image_polarity, NULL, NULL, NULL},
    {"has_clear", (getter)NL_get_has_clear, NULL, NULL, NULL},
    {"op_count", (getter)NL_get_op_count, NULL, NULL, NULL},
    {"min_trace_width_mm", (getter)NL_get_min_trace, NULL, NULL, NULL},
    {"drill_diameters_mm", (getter)NL_get_drill_diams, NULL, NULL, NULL},
    {"attributes", (getter)NL_get_attrs, NULL, NULL, NULL},
    {"ops", (getter)NL_get_ops, NULL, NULL, NULL},
    {"masked_macros", (getter)NL_get_masked_macros, NULL, NULL, NULL},
    {NULL, NULL, NULL, NULL, NULL}
};

static PyMethodDef NL_methods[] = {
    {"compute_bbox", (PyCFunction)NL_compute_bbox, METH_NOARGS, "Recompute layer bbox."},
    {NULL, NULL, 0, NULL}
};

static PyTypeObject NativeLayerType = {
    PyVarObject_HEAD_INIT(NULL, 0)
    .tp_name = "gerber_renderer._fast.NativeLayer",
    .tp_basicsize = sizeof(NativeLayerObject),
    .tp_itemsize = 0,
    .tp_dealloc = (destructor)NativeLayer_dealloc,
    .tp_flags = Py_TPFLAGS_DEFAULT,
    .tp_methods = NL_methods,
    .tp_getset = NL_getset,
};

static int extract_char_buf(PyObject *obj, const char **out_ptr, Py_ssize_t *out_len, Py_buffer *view, int *used_view) {
    *used_view = 0;
    if (PyUnicode_Check(obj)) {
        *out_ptr = PyUnicode_AsUTF8AndSize(obj, out_len);
        return (*out_ptr != NULL) ? 0 : -1;
    }
    if (PyObject_GetBuffer(obj, view, PyBUF_SIMPLE) == 0) {
        *out_ptr = (const char *)view->buf;
        *out_len = view->len;
        *used_view = 1;
        return 0;
    }
    PyErr_SetString(PyExc_TypeError, "Expected str or bytes-like object");
    return -1;
}

static PyObject *py_parse_gerber(PyObject *self, PyObject *args, PyObject *kwds) {
    (void)self;
    static char *kwlist[] = {"source", "base_dir", NULL};
    PyObject *src_obj = NULL;
    const char *base_dir = NULL;
    if (!PyArg_ParseTupleAndKeywords(args, kwds, "O|z", kwlist, &src_obj, &base_dir)) return NULL;

    const char *buf = NULL;
    Py_ssize_t len = 0;
    Py_buffer view;
    int used_view = 0;
    if (extract_char_buf(src_obj, &buf, &len, &view, &used_view) < 0) return NULL;

    NativeLayerObject *obj = PyObject_New(NativeLayerObject, &NativeLayerType);
    if (!obj) {
        if (used_view) PyBuffer_Release(&view);
        return NULL;
    }
    obj->cached_ops = NULL;
    obj->cached_masked_macros = NULL;
    obj->cached_attrs = NULL;

    /* Copy base_dir pointer before releasing GIL (safe since string lives in args) */
    Py_BEGIN_ALLOW_THREADS
    parse_gerber_c(&obj->layer, buf, (size_t)len, base_dir);
    Py_END_ALLOW_THREADS

    if (used_view) PyBuffer_Release(&view);
    return (PyObject *)obj;
}

static PyObject *py_parse_excellon(PyObject *self, PyObject *args, PyObject *kwds) {
    (void)self;
    static char *kwlist[] = {"source", "reference_bbox", NULL};
    PyObject *src_obj = NULL;
    PyObject *ref_bb = Py_None;
    if (!PyArg_ParseTupleAndKeywords(args, kwds, "O|O", kwlist, &src_obj, &ref_bb)) return NULL;

    const char *buf = NULL;
    Py_ssize_t len = 0;
    Py_buffer view;
    int used_view = 0;
    if (extract_char_buf(src_obj, &buf, &len, &view, &used_view) < 0) return NULL;

    int has_ref = 0;
    double bx0 = 0, by0 = 0, bx1 = 0, by1 = 0;
    if (ref_bb != Py_None) {
        if (!PyArg_ParseTuple(ref_bb, "dddd", &bx0, &by0, &bx1, &by1)) {
            if (used_view) PyBuffer_Release(&view);
            return NULL;
        }
        has_ref = 1;
    }

    NativeLayerObject *obj = PyObject_New(NativeLayerObject, &NativeLayerType);
    if (!obj) {
        if (used_view) PyBuffer_Release(&view);
        return NULL;
    }
    obj->cached_ops = NULL;
    obj->cached_masked_macros = NULL;
    obj->cached_attrs = NULL;

    Py_BEGIN_ALLOW_THREADS
    parse_excellon_c(&obj->layer, buf, (size_t)len, has_ref, bx0, by0, bx1, by1);
    Py_END_ALLOW_THREADS

    if (used_view) PyBuffer_Release(&view);
    return (PyObject *)obj;
}

static int str_is_ascii(const char *s) {
    if (!s) return 1;
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        if (*p >= 0x80) return 0;
    }
    return 1;
}

static PyObject *render_layers_svg_impl(PyObject *args, PyObject *kwds, int mode) {
    /* mode: 0 = return str, 1 = return bytes, 2 = write directly to file path */
    static char *kwlist_str[] = {
        "layers", "bbox", "max_height", "background", "margin_mm", "mirrored", "scale_override", NULL
    };
    static char *kwlist_file[] = {
        "layers", "output_path", "bbox", "max_height", "background", "margin_mm", "mirrored", "scale_override", NULL
    };
    PyObject *layers_seq = NULL;
    const char *out_path = NULL;
    PyObject *bbox_obj = Py_None;
    double max_height = 500.0;
    PyObject *bg_obj = NULL;
    double margin_mm = 0.0;
    int mirrored = 0;
    PyObject *scale_ov_obj = Py_None;

    if (mode == 2) {
        if (!PyArg_ParseTupleAndKeywords(args, kwds, "Os|OdOdpO", kwlist_file,
                &layers_seq, &out_path, &bbox_obj, &max_height, &bg_obj, &margin_mm, &mirrored, &scale_ov_obj))
            return NULL;
    } else {
        if (!PyArg_ParseTupleAndKeywords(args, kwds, "O|OdOdpO", kwlist_str,
                &layers_seq, &bbox_obj, &max_height, &bg_obj, &margin_mm, &mirrored, &scale_ov_obj))
            return NULL;
    }

    int has_bb = 0;
    double bx0 = 0, by0 = 0, bx1 = 0, by1 = 0;
    if (bbox_obj != Py_None) {
        if (!PyArg_ParseTuple(bbox_obj, "dddd", &bx0, &by0, &bx1, &by1)) return NULL;
        has_bb = 1;
    }

    const char *bg = "white";
    if (bg_obj != NULL) {
        if (bg_obj == Py_None) bg = NULL;
        else {
            bg = PyUnicode_AsUTF8(bg_obj);
            if (!bg) return NULL;
        }
    }

    int has_sc = 0;
    double sc_ov = 1.0;
    if (scale_ov_obj != Py_None) {
        sc_ov = PyFloat_AsDouble(scale_ov_obj);
        if (PyErr_Occurred()) return NULL;
        has_sc = 1;
    }

    PyObject *fast_seq = PySequence_Fast(layers_seq, "layers must be a sequence");
    if (!fast_seq) return NULL;
    Py_ssize_t n = PySequence_Fast_GET_SIZE(fast_seq);

    int all_ascii = str_is_ascii(bg);
    SvgLayerSpec *specs = (SvgLayerSpec *)malloc((size_t)(n > 0 ? n : 1) * sizeof(SvgLayerSpec));
    for (Py_ssize_t i = 0; i < n; i++) {
        PyObject *item = PySequence_Fast_GET_ITEM(fast_seq, i);
        PyObject *lyr_obj = NULL;
        const char *col = NULL;
        double op = 1.0;
        if (!PyArg_ParseTuple(item, "Osd", &lyr_obj, &col, &op)) {
            free(specs); Py_DECREF(fast_seq); return NULL;
        }
        if (!PyObject_TypeCheck(lyr_obj, &NativeLayerType)) {
            free(specs); Py_DECREF(fast_seq);
            PyErr_SetString(PyExc_TypeError, "Expected NativeLayer instance");
            return NULL;
        }
        if (all_ascii && !str_is_ascii(col)) all_ascii = 0;
        specs[i].layer = &((NativeLayerObject *)lyr_obj)->layer;
        specs[i].color = col;
        specs[i].opacity = op;
    }

    StrBuf out;
    int io_err = 0;
    size_t written_len = 0;
    Py_BEGIN_ALLOW_THREADS
    render_layers_svg_c(specs, (int)n, has_bb, bx0, by0, bx1, by1,
                        max_height, bg, margin_mm, mirrored, has_sc, sc_ov, &out);
    if (mode == 2) {
        FILE *fp = fopen(out_path, "wb");
        if (!fp) {
            io_err = 1;
        } else {
            written_len = fwrite(out.data, 1, out.len, fp);
            if (written_len != out.len) io_err = 2;
            fclose(fp);
        }
        sb_free(&out);
    }
    Py_END_ALLOW_THREADS

    free(specs);
    Py_DECREF(fast_seq);

    if (mode == 2) {
        if (io_err) {
            PyErr_SetFromErrnoWithFilename(PyExc_OSError, out_path);
            return NULL;
        }
        return PyLong_FromSize_t(written_len);
    }
    if (mode == 1) {
        PyObject *res = PyBytes_FromStringAndSize(out.data, (Py_ssize_t)out.len);
        sb_free(&out);
        return res;
    }
    /* Fast pure-ASCII PyUnicode construction (skips UTF-8 scan!) */
    PyObject *res;
    if (all_ascii) {
        res = PyUnicode_New((Py_ssize_t)out.len, 127);
        if (res) memcpy(PyUnicode_1BYTE_DATA(res), out.data, out.len);
    } else {
        res = PyUnicode_FromStringAndSize(out.data, (Py_ssize_t)out.len);
    }
    sb_free(&out);
    return res;
}

static PyObject *py_render_layers_svg(PyObject *self, PyObject *args, PyObject *kwds) {
    (void)self;
    return render_layers_svg_impl(args, kwds, 0);
}

static PyObject *py_render_layers_svg_bytes(PyObject *self, PyObject *args, PyObject *kwds) {
    (void)self;
    return render_layers_svg_impl(args, kwds, 1);
}

static PyObject *py_render_layers_svg_file(PyObject *self, PyObject *args, PyObject *kwds) {
    (void)self;
    return render_layers_svg_impl(args, kwds, 2);
}

static PyMethodDef FastMethods[] = {
    {"parse_gerber", (PyCFunction)(void (*)(void))py_parse_gerber, METH_VARARGS | METH_KEYWORDS, "Fast native C11 Gerber parser."},
    {"parse_excellon", (PyCFunction)(void (*)(void))py_parse_excellon, METH_VARARGS | METH_KEYWORDS, "Fast native C11 Excellon parser."},
    {"render_layers_svg", (PyCFunction)(void (*)(void))py_render_layers_svg, METH_VARARGS | METH_KEYWORDS, "Fast native C11 SVG renderer (returns str)."},
    {"render_layers_svg_bytes", (PyCFunction)(void (*)(void))py_render_layers_svg_bytes, METH_VARARGS | METH_KEYWORDS, "Fast native C11 SVG renderer (returns UTF-8 bytes)."},
    {"render_layers_svg_file", (PyCFunction)(void (*)(void))py_render_layers_svg_file, METH_VARARGS | METH_KEYWORDS, "Fast native C11 SVG renderer (writes directly to disk with GIL released)."},
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef fastmodule = {
    PyModuleDef_HEAD_INIT,
    "_fast",
    "Native C11 high-performance Gerber/Excellon parser and SVG renderer.",
    -1,
    FastMethods,
    NULL, NULL, NULL, NULL
};

PyMODINIT_FUNC PyInit__fast(void) {
    if (PyType_Ready(&NativeLayerType) < 0) return NULL;
    PyObject *m = PyModule_Create(&fastmodule);
    if (!m) return NULL;
    Py_INCREF(&NativeLayerType);
    if (PyModule_AddObject(m, "NativeLayer", (PyObject *)&NativeLayerType) < 0) {
        Py_DECREF(&NativeLayerType);
        Py_DECREF(m);
        return NULL;
    }
    return m;
}
