# -*- coding: utf-8 -*-
# License LGPL-3.0 or later (http://www.gnu.org/licenses/lgpl).

from odoo.release import version_info

if version_info[0] < 15:
    from odoo.tests import SavepointCase as TransactionCase
else:
    # Odoo 15 and later: TransactionCase rolls back between tests
    from odoo.tests import TransactionCase

from odoo_test_helper import FakeModelLoader


class TestClassLevelSetup(TransactionCase):
    """Exercise the setUpClass/tearDownClass usage of the loader.

    The rest of the suite restores the registry either in `tearDown` or inside
    the test method itself, so the fake models are always gone by the time
    Odoo 18's `check_attrs` cleanup inspects the registry. This class keeps
    them loaded for its whole lifetime, as the first example in
    `FakeModelLoader`'s docstring does, which is what exposed the missing
    `attrs_before` baseline.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.loader = FakeModelLoader(cls.env, cls.__module__)
        cls.loader.backup_registry()
        from .models import ResPartner, ResPartnerExtra

        cls.loader.update_registry((ResPartner, ResPartnerExtra))

    @classmethod
    def tearDownClass(cls):
        cls.loader.restore_registry()
        super().tearDownClass()

    def test_fake_models_are_usable(self):
        partner = self.env["res.partner"].create(
            {"name": "BAR", "test_char": "youhou", "extra2": "quod"}
        )
        self.assertEqual(partner.name, "FOO-BAR")
        extra = self.env["res.partner.extra"].create(
            {"partner_id": partner.id, "extra": "spam"}
        )
        self.assertEqual(extra.partner_id, partner)

    def test_fake_models_are_baselined(self):
        """The loader's models must not look like registry pollution.

        Without a baseline, `check_attrs` fails every test in this class: the
        new model has no entry at all, and `res.partner` gained the fields of
        the mixin the fake class inherits. Both are undone by
        `restore_registry`, but only once the class is over.
        """
        attrs_before = getattr(self, "attrs_before", None)
        if attrs_before is None:
            self.skipTest("This Odoo version has no check_attrs snapshot")
        self.assertIn("res.partner.extra", attrs_before)
        self.assertIn("test_char", attrs_before["res.partner"])
        # `extra2` is deliberately not checked: it is declared directly on the
        # fake `res.partner` class, so `_setup_base()` keeps the definition it
        # already has instead of rebuilding it, and never setattr's it onto the
        # model. It cannot show up in `vars()`, so it never needs a baseline.
        # Only fields coming from another model -- here `test.mixin` -- do.
