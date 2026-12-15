##################
Code Documentation
##################

*Gramps* provides several general API. The most important is the *gen* module, providing access to all code that can be of interest outside of the Gramps program.

Desktop workspace interfaces
============================

``gramps.gui.workspace`` supplies native section navigation and adaptive
action groups. ``interface.workspace-pins`` holds only registered view IDs;
``interface.desk-layout`` selects ``desk``, ``widgets`` or ``split``. A
missing plug-in leaves its pin inactive. Data is not copied to the settings.

``gramps.gui.recordworkspace.open_record`` resolves a handle against the open
database, then checks the destination view's navigation type and group.
Delayed actions must also check the captured database before calling it.
``ServiceDirectory`` uses one local model for list and compact selection.
Selection is not authorisation to transmit a query or import a result.

The :mod:`gen` Module
=======================

.. automodule:: gramps.gen

Contents:

.. toctree::
   :maxdepth: 2

   gen/gen_lib
   gen/gen
   gen/gen_db
   gen/gen_display
   gen/gen_plug
   gen/gen_proxy
   gen/gen_utils

The Gramps Application
========================

Contents:

.. toctree::
   :maxdepth: 2

   corecli/cli
   coregui/gui
   coregui/gui_widgets
   date
   relationship
   simple

Useful snippets
===================

Contents:

.. toctree::
   :maxdepth: 2

   html
