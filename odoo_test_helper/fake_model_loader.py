# -*- coding: utf-8 -*-
# Copyright 2018 ACSONE (http://www.acsone.eu).
# @author: Laurent Mignon <laurent.mignon@acsone.eu>
# Copyright 2018 Camptocamp SA (http://www.camptocamp.com).
# @author: Simone Orsi <simone.orsi@camptocamp.com>
# Copyright 2020 Akretion (http://www.akretion.com).
# @author: Sébastien BEAU <sebastien.beau@akretion.com>
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

import inspect
import logging

from odoo import models
from odoo.release import version_info
from odoo.tools import OrderedSet

try:
    from odoo.tests.common import SETATTR_SOURCES

    SETATTR_SOURCES.update(
        {
            "update_registry": ("/odoo_test_helper/fake_model_loader.py",),
            "restore_registry": ("/odoo_test_helper/fake_model_loader.py",),
        }
    )
except ImportError:
    pass
try:
    from unittest import mock
except ImportError:
    import mock

from .whitelist import WHITELIST

module_to_models = models.MetaModel.module_to_models
_logger = logging.getLogger(__name__)

# Attribute names that Odoo's own `attrs_before` snapshot tolerates on top of
# `vars(model)`. Kept in sync with TransactionCase.setUpClass.
BASELINE_TOLERATED_ATTRS = frozenset(
    {
        "__annotations__",
        "__annotate_func__",
        "__annotations_cache__",
        "_transient_max_count",
        "_transient_max_hours",
        "_rec_name",
        "_active_name",
    }
)


class FakePackage(object):  # noqa
    def __init__(self, name):
        self.name = name


class FakeModelLoader(object):
    """Loader for Odoo tests fake models.

    Usage on SavepointTestCase:

        from odoo_test_helper import FakeModelLoader

        @classmethod
        def setUpClass(cls):
            super().setUpClass()
            cls.loader = FakeModelLoader(cls.env, cls.__module__)
            cls.loader.backup_registry()
            from .fake_models import MyFakeModelClass1, MyFakeModelClass2
            cls.loader.update_registry(
                (MyFakeModelClass1, MyFakeModelClass2)
            )

        @classmethod
        def tearDownClass(cls):
            cls.loader.restore_registry()
            super().tearDownClass()

    Usage on TransactionCase / HttpCase:

        from odoo_test_helper import FakeModelLoader

        def setUp(self):
            super().setUp()
            self.loader = FakeModelLoader(self.env, self.__module__)
            self.loader.backup_registry()
            from .fake_models import MyFakeModelClass1, MyFakeModelClass2
            self.loader.update_registry(
                (MyFakeModelClass1, MyFakeModelClass2)
            )

        def tearDown(self):
            self.loader.restore_registry()
            super().tearDown()
    """

    _original_registry = None
    _original_module2modules = None
    _module_name = None

    def __init__(self, env, __module__):
        self.env = env
        if hasattr(self.env.registry["base"], "_get_addon_name"):
            # Only before V14
            self._module_name = self.env.registry["base"]._get_addon_name(__module__)
        else:
            self._module_name = __module__.split(".")[2]

    def _check_wrong_import(self):
        version = str(version_info[0])
        modules_to_ignore = WHITELIST.get(version, [])
        for module, odoo_models in module_to_models.items():
            for model in odoo_models:
                module_path = model.__module__
                path = module_path.split(".")
                if module_path not in modules_to_ignore and path[3] == "tests":
                    _logger.warning(
                        "Wrong Import in module {}, the class {} have been already "
                        "imported.\nPlease take a look to the README on how to "
                        "import test class".format(module, model)
                    )

    def backup_registry(self):
        self._check_wrong_import()
        self._original_registry = {}
        self._original_module_to_models = {}
        for model_name, model in self.env.registry.models.items():
            self._original_registry[model_name] = {
                "base": model.__bases__,
                "_fields": model._fields.copy(),
                "_inherit_children": OrderedSet(model._inherit_children._map.keys()),
                "_inherits_children": set(model._inherits_children),
                # used by _update_attrs_baseline() to tell the attributes we
                # are about to add from the ones already there
                "_attrs": set(vars(model)),
            }
        for key in module_to_models:
            self._original_module_to_models[key] = list(module_to_models[key])

    def _clean_module_to_model(self):
        for key in self._original_module_to_models:
            module_to_models[key] = list(self._original_module_to_models[key])
        for key in set(module_to_models.keys()).difference(
            self._original_module_to_models.keys()
        ):
            # remove module that have been added during the test
            del module_to_models[key]

    def _find_attrs_before(self):
        """Return the running test case's `attrs_before` snapshot, if any.

        The snapshot lives on the test case, which we are not given, so recover
        it from the call stack: the documented usage always drives the loader
        from `setUpClass` or `setUp`, whose frame holds `cls` or `self`.

        Returns None on Odoo < 18 (no such snapshot) and whenever the owner
        cannot be identified, in which case we simply change nothing.
        """
        frame = inspect.currentframe().f_back
        try:
            while frame is not None:
                for var_name in ("cls", "self"):
                    attrs_before = getattr(
                        frame.f_locals.get(var_name), "attrs_before", None
                    )
                    if isinstance(attrs_before, dict):
                        return attrs_before
                frame = frame.f_back
        finally:
            del frame
        return None

    def _update_attrs_baseline(self):
        """Teach Odoo 18's `check_attrs` about the models we just built.

        `TransactionCase.setUpClass` snapshots `vars()` of every registry model
        into `cls.attrs_before`, and `check_attrs` fails -- after *every test* --
        any model that has gained attributes since. `update_registry` runs after
        that snapshot: fake models are missing from it entirely, and models a
        fake class extends gain the fields it inherits.

        Neither is pollution, since `restore_registry` undoes both. But with the
        `setUpClass`/`tearDownClass` usage documented above, restoration happens
        once the whole class is done -- long after `check_attrs` has run and
        failed every test in it, whatever those tests assert.

        So fold exactly the attributes we added into the snapshot, and nothing
        else: anything a test itself leaks stays detectable.
        """
        attrs_before = self._find_attrs_before()
        if attrs_before is None:
            return
        original = self._original_registry or {}
        for model_name, model in self.env.registry.models.items():
            known = original.get(model_name, {}).get("_attrs", set())
            added = set(vars(model)) - known
            if not added:
                continue
            if model_name in attrs_before:
                attrs_before[model_name] |= added
            else:
                # a model that did not exist when Odoo took its snapshot; without
                # an entry `check_attrs` falls back to the attributes of `base`
                attrs_before[model_name] = added | BASELINE_TOLERATED_ATTRS

    def update_registry(self, odoo_models):
        # Since V13 field are computed at the end
        # In the setup of your test if you create or modify a record that
        # need to be recomputed we need to recompute them before reloading
        # the registry
        if hasattr(self.env, "flush_all"):  # Odoo 16 and later
            self.env.flush_all()
        elif hasattr(self.env.all, "tocompute"):
            to_recompute_models = set()
            for field, _vals in self.env.all.tocompute.items():
                to_recompute_models.add(field.model_name)
            for model in to_recompute_models:
                self.env[model].recompute()

        # In case that you are re-using fake model from an other module
        # Odoo have already modify the module_to_models variable
        # It updated everytime we import a python file
        # So we need first to clean this variable
        # then we can inject the fake class in the module_to_models
        # so we can reload the registry correctly with only the given class
        self._clean_module_to_model()
        for model in odoo_models:
            if model not in module_to_models[self._module_name]:
                module_to_models[self._module_name].append(model)

        with mock.patch.object(self.env.cr, "commit"):
            model_names = self.env.registry.load(
                self.env.cr, FakePackage(self._module_name)
            )
            self.env.registry.setup_models(self.env.cr)
            self.env.registry.init_models(
                self.env.cr, model_names, {"module": self._module_name}
            )

        self._update_attrs_baseline()

    def restore_registry(self):
        for key in self._original_registry:
            ori = self._original_registry[key]
            model = self.env.registry[key]
            if hasattr(model, "_BaseModel__base_classes"):  # As of 15.0
                model._BaseModel__base_classes = ori["base"]
            model.__bases__ = ori["base"]
            model._inherit_children = ori["_inherit_children"]
            model._inherits_children = ori["_inherits_children"]
            # Apply same logic as in TransactionCase's `check_attrs`
            changeables = vars(model)
            for field in model._fields:
                if not field.startswith("x_") and field in changeables:
                    delattr(model, field)

            model._fields = ori["_fields"]

        # delete 1st models w/out children
        sorted_models = sorted(
            self.env.registry.models.items(), key=lambda x: x[1]._inherit_children
        )
        for name, __ in sorted_models:
            if name not in self._original_registry:
                del self.env.registry.models[name]

        self._clean_module_to_model()

        # reload is needed to reset correctly the field on the record
        # but only up to Odoo 14
        if version_info[0] < 15:

            with mock.patch.object(self.env.cr, "commit"):
                self.env.registry.model_cache.clear()
                model_names = self.env.registry.load(
                    self.env.cr, FakePackage(self._module_name)
                )
                self.env.registry.setup_models(self.env.cr)
                self.env.registry.init_models(
                    self.env.cr, model_names, {"module": self._module_name}
                )
