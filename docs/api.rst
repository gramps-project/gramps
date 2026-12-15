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

``gramps.gui.recordsearch.comparison_board(local, incoming)`` accepts two
``HintRecord`` values and has no persistence or transport. The text filter
compares sorted values for each claim without normalising spelling, dates or
case. Name and family rows ignore outer whitespace and omit blank entries;
event values remain literal. Sorting does not affect display order. No claim
on either side means there is no row. Screening is independent.

``GedcomBranch.shortlist(names, clues)`` returns a local worker request.
Call ``load(cancelled)`` to obtain a ``SearchPage`` starting at exact names.
Check ``page.gedcom`` and its groups before offering a different scope.
This call never contacts a provider and cannot authorise a citation.

``TreeMatchRequest.prepare(database, handle, pid, session, epoch)`` and
``HistoricalHintRequest.prepare(...)`` in ``gramps.gen.fs.recordhints``
require independent deployment opt-ins. On the worker, call ``fetch(event)``
once. The tree request returns transient ``TreeMatch`` values; the record
request returns ``HistoricalHint`` metadata. Discard either result when the
selection, account, tree or authorisation generation changes. Never submit
a merge or interpret an omitted profile as a rejected suggestion.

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
