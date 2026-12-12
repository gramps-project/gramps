User Guide
==========

Please consult the manual which you find on `our wiki <https://gramps-project.org/wiki/index.php?title=User_manual>`_\ .

Desktop edition 7
-----------------

An update keeps my existing 6.1 profile. I close the running programme before
updating and keep a separate backup of my trees and original media. A separate
installation starts with its own empty profile instead. I install add-ons only
from sources I trust, because add-ons can run code on my computer.

In **Preferences → Appearance**, I can choose **High contrast light** or
**High contrast dark**, increase text size or select **Reduce workspace motion**.
At narrower widths the workspace shows icons instead of some labels. I can
use Tab to reach the controls, and use the search shortcut shown in the
tooltip. A lock beside the tree identifies a read-only review, not a privacy
filter. The tree selector's accessible name also identifies read-only mode.

I can turn on **Use larger controls** for larger buttons, entries and tabs.
This takes priority over compact spacing without changing my saved spacing
choice. **Ctrl+F6** moves between the main controls, navigation, research
tasks, current view and inspector. **Ctrl+Shift+F6** moves backwards. Hidden
panels are skipped. I use **Keyboard shortcuts** to check the actual keys if
another command already uses one of these combinations.

Filter messages wrap in narrow panels. I can select and copy the message.
**Reset** clears the fields; **Find** applies them. If a custom filter cannot
load, I keep the original library, check for a missing add-on or invalid rule
and reopen it before saving changes. I preview a name format in Preferences
before saving it. ``%%`` displays a percent sign.

Before running **Check and Repair**, I back up the tree. The repair counts
removed duplicate family links, keeping the first link in its original order.
It can also convert legacy source references attached to media into citations.
I review the report before continuing to edit the tree.

If a media copy is saved but the display cannot refresh, I reopen the record
instead of making another copy. If a graph renderer fails, I check the error
before using an existing output file: it may still be my earlier report.

My local integration reviews
----------------------------

I enable **Show reviews for this tree and account** on Research desk or in
Connections. The queue contains items I have already opened in native
FamilySearch comparison or import. Enabling it performs no background search
and sends no names, dates or places. I can pause the queue without deleting its
history. A different tree or account has its own queue.

I filter pending, deferred, applied, failed, rejected, hidden or all reviews.
**Not this person** records a local identity decision separately from screening
dismissal and the provider's website hint status. I explicitly choose
**Reopened for review** before applying a previously rejected match.
**Reopen native review** rechecks the local record and provider mapping; source
entries return to their owner's comparison and source review.

**Review a FamilySearch identity** retrieves one profile by its ID, without
requesting a branch or transmitting local identifying facts. I review duplicate
candidates, select an existing unlinked person, or explicitly confirm that I
reviewed local matches before creating a new person. Applying selected fields
uses the existing native transaction and Undo workflow.

Connections **Activity** includes dated local receipts identifying affected
record handles, creation/update/removal operations and changed field names.
It retains past outcomes after later edits or Undo; I inspect the current tree
and change history before retrying an operation. Local import does not accept a
website hint or reverse an online change.

My connection and evidence controls
----------------------------------

In Connections **Data controls**, I can **Disconnect this tree** to stop new
native requests for this tree/account while keeping sign-in and local provider
links. A request already sent cannot be recalled. **Reconnect this tree** enables
future requests without sending one immediately.

**Remove selected person's FamilySearch link** removes the reviewed local
mapping through native Undo. It retains imported facts, evidence and media, and
does not delete the online profile. I can then review that provider identity
against another local person.

**Review transient provider data to forget** previews cached entry counts before
expiring cached responses and active reviews. I reopen reviews to retrieve fresh
data. Imported local records, selected source files, copied media, saved receipts
and credentials remain. Account sign-out remains a separate action.

Native imports mark affected records **FamilySearch · AI restricted**. I retain
that conservative origin marker when copying, merging or backing up in the
native XML/package formats. It restricts the whole record, including mixed
content; it does not authorise disclosure of individual fields. Plain GEDCOM
cannot retain every native tag, so I retain the native recovery copy. External
automation add-ons need their own enforcement of provider restrictions.

My tree status and portable desktop
----------------------------------

Family Tree Manager shows my recorded last-opened time where recent history
contains one. Saved-copy status uses exact receipts from the currently open
tree's session. It identifies missing or changed files and does not infer backup
ownership from filenames. I use **Restore backup** to choose an earlier copy;
an unchanged saved file is not proof of complete recovery.

In the modern **Family Trees** window, I select a SQLite tree and choose
**Check storage**. I can cancel the check or select another tree. A result
belongs only to the selection I checked. A clean result means SQLite found
no storage errors in that check. It tells me nothing about the accuracy of
relationships, missing media, or whether a backup can be restored.

If the file is busy or changes during the check, I wait for other saves to
finish and check again. If the file is missing or unrecognised, I check its
location before opening it. If SQLite reports damage, I keep the original
files, avoid editing them and use **Restore backup** to create a separate tree.

For a closed SQLite tree, **Open read-only** lets me review records without
editing the database or upgrading its schema. I check for **Read Only** in
the window title. This session does not set the tree to reopen automatically.
To edit, I close it and use **Open selected tree**. Read-only access does not
hide private information from me or make an export safe to share.

Family trees no longer create or enforce Gramps's application-level ``lock``
marker file when opened. Opening a tree from Family Tree Manager, recent trees,
autoload, or the command line succeeds directly without "Database is locked" or
"Break the lock?" prompts, and any legacy ``lock`` file left by an earlier
version is cleared when the tree is opened writable. SQLite coordinates brief
overlapping transactions using a 30-second busy timeout; if I open the same
tree in two desktop windows at once, each window still keeps its own in-memory
view and undo queue until reloaded.

On the **Research desk**, the local **Research assistant** inspects only the
open tree to surface uncited claims, missing vital/parent records, chronology
conflicts (death before birth, recorded lifespans over 115 years, or
non-post-mortem events recorded before birth or after death), and possible
same-name duplicates. **Record a search…** stages a structured search-log entry
(including negative searches and multi-line notes) in the native Note editor.
**Preview research brief…** provides keyboard-navigable local and privacy-checked
shareable text with explicit copy, note-staging, and local file-save choices.
The **People who most need evidence** worklist scans recorded claims locally
with live progress, **Cancel scan**, direct per-person **Plan** and **Open**
actions, and **Save summary…** for a local plain-text worklist report.

I start a portable delivery with **Gramps.exe**, keeping the complete
folder together in a writable location. My settings, trees, backups and local
review history live under its **profile** folder. The first launch starts with an
empty isolated profile. I retain that profile when moving the portable folder;
I do not replace it with another delivery's empty profile.

When a **Gramps-Setup.exe** file is supplied, it offers two choices.
**Upgrade/update an existing installation** replaces the programme files in the
folder I select and keeps that folder's profile, family trees and settings.
**Install as a separate programme** creates a different folder with a new empty
profile and its own shortcuts and uninstall entry, leaving my other copy
unchanged. Before updating, I close Gramps; Setup refuses to
update a folder while the programme there is still running. Uninstalling a
setup-installed copy also keeps its profile unless I explicitly choose to
remove it.

Editing an owner's postal Address
---------------------------------

The **Address Editor** keeps street, locality, city, state, country, postal code,
phone, date, privacy, citations and Note memberships in a separate draft.
Saving the parent Person or Repository while this editor is open does not save
unaccepted Address changes. **Cancel**, Escape, owner close or window close
discards the unpublished draft.

**OK** checks the original writable tree, owner list and complete original
Address before returning accepted fields to the same Address identity in the
owner's draft. Duplicate-looking Address rows retain their order and independent
objects. I still save the parent through its normal Save and Undo workflow.

A stale or refused acceptance keeps the draft for review. An unconfirmed
callback cannot repeat acceptance; I inspect the owner's Addresses before
another change. Creating or editing a shared Citation or Note still saves that
record separately. Cancelling this Address draft discards unpublished membership
changes while retaining those separate shared-record saves.

Editing an owner's Internet Address
-----------------------------------

In an owner's **Internet** section, **Add** or **Edit** opens a separate Internet
Address draft. Address, description, custom type and privacy stay in that draft
until **OK**. Saving the parent owner while this editor is open does not save
an unaccepted URL edit. **Cancel**, Escape, owner close or window close discards
the unpublished URL draft.

**OK** returns the accepted fields to the original owner's draft, preserving the
existing URL's identity and ordered duplicates. It does not save the owner.
I still use the owner's native Save and Undo workflow. If that owner, list,
URL or original writable tree changes, the URL draft stays open for review.
An unconfirmed acceptance cannot be repeated; I inspect the owner's Internet
addresses before making another change.

**Jump** remains an explicit action on the address in this draft. Accepting or
cancelling does not launch it, change its scheme or normalise its text.

Editing Place formats and the default
-------------------------------------

In **Preferences → Text → Place format → Edit**, I work with separate format
drafts. Selecting another row retains valid changes in this draft catalogue.
Invalid levels stay in their fields with an explanation. Add and Remove affect
the draft; the first **Full** format remains protected. Names, languages, level
slices, populated-place offsets, street modes and reversed display retain their
native meanings. Duplicate names remain supported.

**Use this format as default** makes an explicit draft choice. The default label
shows that choice separately from the row I am editing. Removing another row or
renaming a format keeps the selected default's identity. Removing the default
chooses Full. An unavailable saved index stays labelled and uses Full for display
until I deliberately choose another format.

**Apply and Close** checks the original catalogue, Preferences/tree context and
saved file, then writes a complete replacement XML file before updating the
live catalogue and default selection. **Cancel**, Escape or window close
discards unpublished changes. Closing alone does not reset the default to Full.

A conflict or file-access failure retains the draft and preceding saved file.
When the saved file is confirmed unchanged, I can correct access and explicitly
retry Apply. An unconfirmed save or a failure after saving blocks replay and
distinguishes saved formats from an unconfirmed live display. I cancel and
inspect current formats before another change.

Authoring custom Name formats
-----------------------------

In **Preferences → Text → Name format → Edit**, **Add** creates a private
suggested format. It becomes an accepted tree format only after I enter a
complete template and press Enter. An empty or invalid template stays in the
editor with an explanation. The example uses the actual translated or quoted
template, keeping literal punctuation and characters.

Escape discards that inline draft and restores Add, Edit and Remove. Closing
discards any unfinished inline draft while retaining separately accepted
formats. Accepting an existing template selects its existing entry instead of
creating a duplicate identity. Accepting a previously inactive custom template
reactivates its existing ID. Removing a custom format retains its inactive
definition and uses **Surname, Given Suffix** only if I removed the default.

The default selector retains its ID through catalogue changes. If the original
tree or formats change while I edit, my draft stays visible for review in a
fresh editor. Unconfirmed publication blocks replay and retains the draft text.
Accepted definitions use the normal tree-metadata save lifecycle.

The **Name Editor** identifies a saved inactive or unavailable display/sort
format explicitly, including its ID and default fallback. Opening or cancelling
the editor retains that value. I choose another format deliberately.

Editing links in a Note
-----------------------

In the **Link Editor**, changing link type retains my address or record choice
for each type. A malformed address or missing recorded target stays visible
with an explanation. I can choose a replacement without losing the recorded
address. **New** and **Edit** use the normal record editors; their record saves
remain separate from accepting the link.

**OK** changes the text range selected when I opened the editor. Retargeting an
existing link changes all ranges belonging to that link, keeping the text and
other formatting. One native **Undo** restores its preceding target; **Redo**
reapplies the accepted target. **Cancel**, Escape or window close discards the
unpublished link draft.

If the Note content, link occurrence or original writable tree changes, the
draft stays open with an explanation instead of applying to another selection.
I close it and reopen the link from the current Note. An unconfirmed acceptance
blocks repeated saves and asks me to inspect the Note and its Undo history.

Keeping Name grouping choices
----------------------------

In the **Name Editor**, changing or choosing the primary surname refreshes that
surname's inherited grouping. A grouping I deliberately enter for this Name
remains when I change surnames. Read-only grouping controls remain inactive.
**Cancel** or an unaccepted close restores the complete original Name, including
its local grouping override.

**OK** prepares the accepted grouping before returning the same Name object to
its owner's draft. A choice to group all matching surnames remains a separate,
confirmed shared-tree action. The question names the current surname and its
current mapping. If the Name, tree or mapping changes while I decide, the editor
retains the draft so I can review current values. Choosing to return to the
editor leaves that draft unpublished.

Shared grouping changes still wait until the Name Editor closes before rebuilding
views. If that step fails, the result explains that the Name was already sent to
its owner's draft and that shared grouping completion is unconfirmed. It does
not repeat Name acceptance. I inspect the owner's draft and saved grouping before
another change.

Saving shared Tag priority order
-------------------------------

In **Organize Tags**, **Up/Down** arranges a local priority draft. Name and colour
edits save separately through their own editor. **Close** saves the order only
when the original writable tree, complete tag catalogue and saved priorities
still match the catalogue I opened or deliberately reloaded. Current names and
colours are kept when publishing priorities.

A conflict or save failure keeps the order draft open with an explanation.
**Reload Saved Order** asks before replacing an unpublished order and reads the
complete saved catalogue before replacing its rows. A read failure retains the
preceding rows. **Discard Order and Close** abandons that local order while
keeping separate name and colour saves. Closing with the window button also
asks before discarding an unpublished order.

If save completion or tag removal is unconfirmed, further catalogue changes are
blocked. I discard the local presentation and inspect saved tags before a fresh
edit. A priority failure with the complete original saved order still present
and no pending transaction leaves an explicit **Close** retry available.

Editing a shared Tag name and colour
-----------------------------------

I edit a shared Tag in a separate name and colour draft. **Cancel**, Escape or
window close discards unpublished changes. An empty name leaves the editor open
so I can correct it. Duplicate names remain supported.

**OK** checks the original writable tree and the complete saved Tag, including
its priority. If another edit changed or removed that Tag, my draft remains
available with an explanation. **Reload Saved Tag** reads current values and
asks before replacing unpublished name or colour changes. A failed reload keeps
the draft. Saving name and colour keeps the Tag's existing priority.

A confirmed save updates the shared Tag through the native Undo transaction.
Creating a Tag uses the current catalogue count for its initial native priority.
Automatic assignment to selected records and organiser row updates happen only
after confirmed success in the original tree. If a backend failure leaves the
save outcome unconfirmed, repeating **OK** is blocked. I close the editor and
inspect the saved Tag before starting another edit. A failure with an unchanged
saved Tag and no pending transaction retains explicit retry of the current draft.

Changing calendars in the Date Editor
------------------------------------

I choose the calendar that my date fields describe. An empty draft remembers
that choice, so a later conversion interprets the date I entered in that
calendar. Changing calendars captures my complete numeric edits and New Year
choice before converting a detached date and replacing the month lists.

If conversion fails or the result cannot fit the editor's numeric range, my
previous calendar, month lists and entered fields remain available with an
explanation. I can correct those fields or choose another calendar. A fixed
New Year is cleared only after the previous date has been captured. Dual-dated
years retain the native Julian representation and keep calendar selection
locked; an unsuccessful transition leaves the previous draft. **Text only**
keeps numeric and calendar controls inactive. The second Gregorian picker is
available only for a date range or span.

Gregorian pickers apply their day, month and year together. Preview updates do
not change my entered fields. **OK** validates the current draft again and
returns a detached date. **Cancel** keeps the original date unchanged.

Reading Check and Repair outcomes
--------------------------------

I keep a backup before proceeding with **Check and Repair Database**. Its native
warning still explains that the batch operation clears Undo history. Repairs
run once, followed by any required reference-map maintenance and view refresh.

If a stage fails, the retained, selectable results distinguish a completed and
saved repair transaction from an unconfirmed outcome. A transaction error can
occur after changes were saved; the results do not promise that those changes
were reverted. Reference-map maintenance has its own outcome. The report says
that maps were rebuilt only when that stage completed. Observations collected
before a failure remain available without being labelled saved fixes.

**Retry View Refresh**, when available after confirmed saved repairs, requests
only a refresh of the original tree's views. It does not repeat repairs or
reference-map maintenance. A changed, closed or read-only tree, another pending
transaction, or notifications disabled by another operation prevents that
request. A further repair starts from a fresh launch and the native warning.
Progress and notifications acquired by this operation are released on exit;
any cleanup failure appears alongside the original result.

Choosing a CSV format
---------------------

I open **CSV Dialect** in list configuration to choose the shared format for CSV
import, import review, list export and genealogy export. A deliberate format or
delimiter choice applies immediately for this session. **Custom** keeps its
identity when I change application language. Existing English and current-language
Custom choices remain readable; choosing Custom or changing its delimiter records
the stable identity.

Opening the page leaves my saved values unchanged. An unavailable saved format
appears with its literal value and an explanation. I choose an available format
to recover it. A saved delimiter outside the standard list remains visible; I
can retain a valid single character or choose another delimiter. Custom rejects
empty or multiple characters, line breaks and the null character. Choosing
Custom with an invalid saved delimiter keeps the explanation and enables the
delimiter control so I can correct it.

Invalid or unavailable settings stop CSV import before records are written.
Both export routes resolve those settings before opening the destination, so
a settings error leaves an existing output file intact. Import review reports
the delimiter actually used by the selected format. Review describes settings
at review time; import reads the current settings when I start it.

Finding and selecting existing records
-------------------------------------

I type a Find draft and choose **Find** to apply it. **Clear** applies the empty
search. Clicking a column header sorts the last successfully applied results
while keeping my unfinished text and search choice available. If reading or
preparing replacement results fails, the preceding complete results, applied
query, sort and marks remain. **Retry Last Request** retries the failed query and
sort; **Find** applies my current draft instead.

Sorting or refreshing retains every surviving marked record, expanded group,
keyboard row and viewport anchor. Source and Citation rows retain their own
record types. **OK** rereads the complete selection from the original open tree.
If a marked record disappears or cannot be read, the selector remains open and
returns nothing. I can choose **OK** to retry that reading, adjust my marks, or
use **Find/Clear** to refresh. Closing or changing trees retires this selection.

In the Media selector, thumbnails are prepared in small GTK slices. My preceding
complete preview remains until the complete current selection can be shown.
If preview preparation fails or media records change, the visible message
explains that the retained preview may describe earlier choices. **Retry Preview**
reads my current selection. Thumbnail failure does not change which records I
marked, and **OK** reads those records separately. Adding several Media records
to Gallery uses each record's handle while retaining the original attachment
workflow and order.

Configuring list columns
------------------------

I open the list's **Columns** configuration to arrange a local draft. I can drag
rows or select one and use **Move Up/Move Down**. Display toggles remain local
until **Apply**. The first hierarchy column stays fixed and visible. Allocated
widths stay with their column identities; hidden columns and the elastic final
column retain their configured widths.

**Apply** prepares complete results before replacing the current list. It keeps
my applied filter, unfinished Find choice/text, sidebar drafts, surviving marks,
expanded groups and scroll position. The original native column workflow sorts
the first visible column in ascending order. If preparation fails or the original
list/tree/settings change, the draft remains available with an explanation.

If the columns apply for this session but their settings cannot be saved, I use
**Retry Saving Columns**. That action retries persistence only. It does not
rebuild the list or apply Find. A changed owner or independent column change
prevents saving the earlier values. **Reload Current Columns** reads the
original list's current settings and asks before discarding unapplied draft
choices. Closing this page discards its unpublished choices; the configuration
window retains its usual session-settings and failed-save close controls.

Saving and recovering report books
---------------------------------

I use **Save book** to retain the current ordered sections and their options and
styles. The continuing composition keeps its paper, orientation, units, custom
size, margins, format and destination. Saving again under another name keeps
separate saved choices. Opening a saved book detaches its section options from
the saved entry, so later composition edits do not change that saved copy.
If a report or option prevents preparation, my current composition and saved
entries remain available and Save can be retried after I correct the cause.

Saved-book loading is complete or retains the preceding reading. A malformed
file or unavailable report add-on shows its file/book/report details and prevents
a partial catalogue from being saved over the original. I repair or restore the
file, or restore the required report add-on, then choose **Retry reading saved
books**. My current composition remains available throughout that recovery.

If writing fails, pending saved-book changes remain in the window. I can correct
the cause and retry saving or closing. I can also choose to reread the file: if
pending saved changes exist, the confirmation explains that a successful read
will discard those pending saves while retaining my current composition. A failed
read retains both. Files changed externally, read-only files and files with hard
links require an explicit recovery choice; previous saved contents and file
permissions are preserved. Book-list writes retain their existing close-time
persistence and staged-removal behaviour.

Saving retains the existing XML format. Plain option values are detached without
copying a database or report service. An add-on with an unsupported object value
or cyclic option graph reports the affected option instead of sharing it silently
with a saved copy. The command-line book action also reports complete-read
failures before attempting name lookup.

Editing the current tree's owner information
-------------------------------------------

In **Database Owner Editor**, I edit a draft of this tree's owner name and
contact details. **OK** applies the draft through the tree's existing owner
metadata workflow. **Cancel** or closing the editor discards the draft. Owner
metadata keeps its normal database-close persistence and export behaviour; it
does not become a record Undo step.

**Copy Preferences to draft** fills the nine visible fields from my application
Preferences while retaining other inherited owner fields. I still choose **OK**
to apply those values to this tree. **Copy draft to Preferences** is a separate
application-wide action: its confirmation explains that it replaces my default
researcher fields for other trees and saves Preferences. Cancelling the tree
draft does not undo that explicit Preferences change. Both copy controls remain
available from the keyboard; a read-only tree permits copying its existing owner
to Preferences but prevents applying a changed owner.

Applying checks the original tree, write permission and complete owner baseline.
If another change replaced the owner, I reopen the editor to read the current
details. A failed application leaves the draft visible. If the backend's result
is uncertain, repeated application is blocked and the explanation directs me to
inspect the current owner. Failed Preferences copying attempts to restore only
the researcher fields it changed, preserves independent edits and retains the
draft for an explicit retry. Changing or closing the tree retires its owner
editor and releases the private draft.

Editing and recovering document styles
-------------------------------------

I open **Style Editor** from a report to manage its **Document Styles**. Add,
edit and delete affect a local draft. **Save** in the inner editor returns that
style to the manager; **OK** in Document Styles saves the complete set and then
updates the report. **Cancel** in the inner editor leaves the manager draft
unchanged. **Cancel** in the manager preserves the report and its saved file.

I give each custom style a non-empty name other than the reserved stored name
``default``. Saving under another existing name asks me whether to replace it.
Saving an existing style under a new name creates another style and retains the
original. Names remain exact identities even when a custom name matches the
translated default label. The built-in default remains protected from editing
and deletion. After saving, the report retains its surviving selection; deleting
that selected style returns the report to the built-in default.

Invalid values and failed saves leave the draft open. Saved files are replaced
only after the complete UTF-8 contents have been prepared, with the existing
file's permissions retained. An unreadable or malformed file stays intact and
does not contribute a partial set of styles. I can use the default report style
while I repair or restore the file, then choose **Retry Reading** in Document
Styles. If another process changes the file, I reopen the report to read its
current contents before editing again. Read-only files and files with hard links
require a separate writable copy or permission correction before saving.

Reading exact Undo History changes
---------------------------------

I use **Undo History** to select the exact saved step I intend to revisit. Undo
and Redo keep the original transaction order. The action labels count history
steps; each step can contain several record changes and reference updates.

**Read selected change** shows every ordered journal entry, including repeated
changes to a record. I select an occurrence to read its recorded **Before** and
**After** fields. These are historical saved values, independent of the record's
current name or ID. Notes retain styled content. A missing side identifies an
addition or deletion; reference bookkeeping and unsupported saved fields remain
inspectable as literal data. This reader makes no changes and follows no links.

If the queues change, I refresh their complete reading before choosing an action.
A failed refresh retains the previous rows and does not repeat Undo or Redo.
**Clear history** applies only to the confirmed queues and leaves saved tree
records intact. It removes the available Undo and Redo steps.

An aborted application leaves its history queues in place. A change reported as
saved remains separate from a later display-notification failure. If commit or
rollback completion is uncertain, further history changes stay blocked for that
tree session; reopening this dialog does not certify recovery. I inspect the
saved tree before taking further recovery action. Changing trees or closing the
window retires its private readers and transaction identities.

Reading and reusing Clipboard items
----------------------------------

Source/Citation attributes, DNA attributes and shared-ancestor details retain
their complete native copied fields. Shared-ancestor entries preserve their
recorded description and Person link without drawing a relationship conclusion.

I use **Copy** or drag native records and details into the Clipboard. Primary
records stay linked to their original open tree session. Embedded details keep
their complete copied fields, including repeated references. Their linked records
must still be available in that session before I reuse them. Details with no
record links and plain text can be reused independently of a tree.

**Status** explains unavailable items; their last complete reading stays visible.
I choose **Read retained details** to inspect copied fields, ordered occurrences
and literal linked handles. A retained Note shows its complete styled content and
Flowed or Preformatted presentation. This reading does not edit the saved copy
or follow its links. **See details** opens the live linked record through its
native editor, separately from the retained reading.

A drag keeps the selection I started with. Reusing a copied detail creates a
native copy rather than moving the original editor occurrence. Multi-item capture
keeps the complete supported batch; a failed capture leaves earlier Clipboard
items in place. Clipboard row ordering is available when the list is unsorted.

I can create a filter from selected records of the clicked record type. Its IDs
are matched literally, including punctuation. **Paste** shows and focuses the
Clipboard. **Clear** removes only Clipboard entries. Closing the window retains
its entries for the session; it closes private readers and pending actions.
Switching trees retires open readers and linked reuse from the previous session.

Keeping and organising typed bookmarks
-------------------------------------

I use **Add Bookmark** for the selected record in my current native view. In the
Evidence Workspace this bookmarks the Source. Each record type keeps its own
bookmarks, including DNA tests and matches. The Citation Tree still accepts only
Citations; I switch to Sources to bookmark a Source.

I use **Organize Bookmarks** to move or remove entries, including unavailable
ones. An unavailable entry stays visible until I remove it or the original target
is deleted through the native workflow. A missing linked record can affect the
label without removing the bookmark. Closing the organiser by Close, Escape or
the title bar preserves changes once. Switching trees retires its old actions.
The existing bookmark shortcuts and saved column sizes remain available.

Returning to recent native records
----------------------------------

I use **Back** and **Forward** to revisit the recorded navigation sequence for
the current record type and navigation group. Repeated visits remain in that
sequence. Selecting another record after going Back replaces only the future
branch. The recent-record menu lists up to ten prior records, newest first,
separately from that sequence; the current record is excluded. The native
number shortcuts and mouse Back/Forward buttons remain available.

Removing a later visit keeps my current record selected. If my current visit is
removed, I return to the nearest surviving earlier visit, or the first later
visit when no earlier one remains. Removing the final visit clears its details.
An out-of-range Back/Forward request leaves navigation unchanged.

Recent actions belong to their captured tree, record type and navigation group.
Switching views or trees retires those actions; unavailable records remain
labelled in the menu without navigation. Saved dependent records and display
preferences refresh labels. Read-only navigation keeps its existing behaviour.
History remains session navigation rather than a record edit or Undo operation.

Reading exact native Citation visits
-----------------------------------

I use the original Person, Family, Event, Place and Media **Citations** Research
Widgets to read evidence grouped by shared Source. The Source/Date, Volume/Page,
Confidence Level, Author and Publisher columns retain their saved preferences.
Each Citation visit stays separate, including repeated references and visits
through different Events, Places, Media attachments or Family occurrences.

The selected explanation identifies my reading root, the actual primary owner,
the secondary detail path and the Citation's position within that evidence field.
Direct citations on an Event participation appear even when its shared Event is
unavailable. Missing Citation, Source and linked owner records retain their
recorded links and available reference-owned evidence.

Double-click, Return or **Edit shared Citation/Source** opens the reusable record.
**Open evidence owner** opens the actual owning record. **Edit owning detail**
selects the exact Name, Attribute, Address, Association, LDS ordinance, Event
participation or Media attachment in its original native editor. For an attribute
inside a participation or attachment, I use its recorded position in that enclosing
detail. An unavailable linked record can prevent that detail editor from opening;
the retained reference remains readable in this widget and its owner.

For direct evidence, **Remove attachment from owner** and the earlier/later actions
stage the exact occurrence in the owner editor. I save the owner to accept the
change; removal keeps the shared Citation. **Create direct Citation** and
**Reuse Citation directly** name the captured owner, including an empty reading
root. Shared records and owning details keep their separate native Save/Cancel
boundaries.

**Refresh complete reading** retains my previous complete table while preparing
all replacement groups. Cancellation or failure keeps that table. Saved Sources,
Citations, owners and display changes retire stale actions and refresh dependent
rows. Closing or replacing the original tree clears the private reading. Tab
visibility uses the same evidence traversal as the table. Individual native
reads, copying, formatting and final GTK publication finish before cancellation
takes effect.

Reading and maintaining native Notes and To Do
---------------------------------------------

The original owner **Notes** and **To Do** Research Widgets keep the full styled Note
preview and previous/next paging. The keyboard table lists each attachment
separately, including repeated handles. Paging follows recorded order even when
the table is sorted. Preformatted Notes retain whitespace without word wrapping;
flowed Notes wrap normally. **Note Notes** previews the active Note itself.

**Edit shared Note** changes the reusable Note. **Remove attachment from owner**
and the order actions open the exact occurrence in its native owner editor;
save that owner to keep the change. Order positions refer to the owner's full
Note list, including ordinary Notes between To Do Notes. Removal keeps the shared
Note. A missing link remains visible with its original position; its type is
unavailable rather than assumed to be To Do.

Owner Notes creation and reuse use the native owner editor and its Save/Cancel
boundary. Owner **Create To Do Note** retains the original immediate behaviour:
the native Note saves first, then a separate **Attach Note** transaction updates
the captured owner. Changing the active record cannot redirect that attachment.
Changed attachment order, a removed owner or a closed/replaced tree prevents
attachment and explains how to reuse the separately saved Note. Unrelated newer
owner fields are retained by rereading the owner. Changing the Note's native type
while editing remains available; the To Do filter follows its saved type.

The dashboard **To Do** Research Widget reads every saved native To Do Note, including
unattached and shared Notes. Its explanation lists all returned linked owners
and distinguishes direct attachments from references inside an owner's details.
Open each exact owner or attach the selected shared Note to an explicitly chosen
record. Newly reused attachments require the owner editor's Save.

**Refresh complete reading** prepares a replacement while retaining the previous
complete table and styled preview. Cancellation or read failure preserves that
reading. Saved Note/type/owner changes refresh it and retire stale authoring.
Closing or replacing the original tree clears the captured private content.

Reading exact native reference owners
-------------------------------------

The original **References** Research Widgets for Person, Family, Event, Place, Source,
Citation, Repository, Media and Note retain their Type, Name and conditional
Date columns. **Refresh complete reading** prepares the complete native backlink
inventory while keeping the last complete table. **Cancel reading** or failure
preserves that table. The native backend's order and repeated returned owners
remain; sorting does not change the captured owner identity.

The selected explanation shows the captured root, owner type, literal native
ID and handle. A backlink identifies a referencing owner; it does not identify
every field or repeated secondary reference within that owner. Double-click,
Return or **Edit referencing record** opens that owner's original native editor
to inspect its actual links. The original middle-click and **Make Active**
navigation remain available. Right-click or Shift-F10 binds the selected menu
to its exact captured owner rather than a later selection. Read-only native
inspection and navigation retain their original safeguards.

Typed drag-and-drop retains the original native record type and payload. A drag
captures its owner when it starts; moving selection cannot substitute another
record. A changed or closed original tree, changed root or changed owner prevents
stale editor/navigation/drag dispatch. Existing supported drag types remain,
including DNA Test owners with their already-established native clipboard type;
unsupported drag types are not converted into another type.

Saved-record or display changes retire stale actions and schedule a complete
replacement. Missing owners remain visible; their unavailable actions stay
disabled. Closing or replacing the tree clears private captured rows, menus and
drag ownership. Native backlink queries, one-record reads/formatting and final
GTK table publication must return before cancellation takes effect.

Authoring native Gallery attachments
-----------------------------------

The original Person, Family, Event, Place, Source and Citation **Gallery**
Research Widgets keep their thumbnail strips, orientation, image crop, non-image
fallback and screen-height sizing. Each recorded attachment remains a separate
occurrence, even when Media and crop values repeat. Missing Media records or
files remain visible with an explanation.

I select a thumbnail or enable **Show attachment table** to search, sort and
select its exact occurrence by keyboard. The explanation shows the captured
owner, position, Media identity, stored and resolved local paths, crop rectangle,
reference privacy, attributes, citations and notes. **Edit Media** opens the
shared record; **Reference actions → Edit attachment** opens the owner's exact
MediaRef in the original native Gallery tab. **Create Media attachment** and
**Reuse Media attachment** are available for an empty owner Gallery. Removal
and earlier/later ordering also use the native owner editor. I save that owner
editor to accept attachment changes; original files are not rewritten by these
attachment controls.

Double-click or Return on a thumbnail explicitly opens its unchanged available
local file in the default application. **Make Active Media** remains in the
thumbnail context menu and is also available from the attachment table. These
reading/navigation actions remain available in a read-only tree. A file that
changes or disappears after capture requires an explicit Gallery refresh before
opening. An external application can make its own changes; closing a Gramps
draft does not undo changes made elsewhere.

**Refresh complete reading** prepares all rows and thumbnails together while
retaining the previous complete Gallery. **Cancel reading** or failure keeps it.
Saved owners, Media and dependent display-record changes retire stale actions
and schedule replacement; Source and Citation galleries observe their own saved
records. Tree closure or replacement clears private thumbnails, paths and menus.
Native thumbnail decoding and file/database reads must return before cancellation
takes effect. Media base-path or external file changes require explicit refresh.

Editing exact Events and Children Research Widget references
----------------------------------------------------

In the original **Person Events**, **Family Events**, **Person Children** and
**Family Children** Research Widgets, I can search, sort and select the native columns
by keyboard. Double-click or Return still opens the shared Event or child
Person. The selected-row explanation identifies the captured root, actual
reference owner, recorded reference position and, for a Person's Family rows,
the exact occurrence in that Person's Family list. Repeated references remain
separate; sorting the table does not change saved reference order.

**Reference actions** is also available by right-click or Shift-F10. I edit an
Event's shared facts separately from its owner's participation role, privacy,
attributes, citations and notes. **Edit participation**, **Remove participation**
and **Move participation up/down** open the original owner editor at the exact
reference. **Create Event** and **Reuse Event** name their Person or Family
owner, including owners with no current Events. I still save the owner editor
to accept participation changes.

For Children, **Edit child relationship**, **Remove child relationship** and
**Move child relationship up/down** target the exact Family-owned ChildRef.
The explanation retains separate father-slot and mother-slot relationship
types, privacy and reference evidence. The table includes every recorded child
without a biological restriction. The Person table's original **Spouse** column
shows the other parent in that Family. **Create child** and **Reuse child** name
the captured Family; the Person's **Choose Family** route also lets me use the
existing native relationship preview to choose a Family or a new Family unit.
The native Family editor saves relationships and reciprocal links together.

**Refresh complete reading** retains the last complete rows while preparing a
replacement. **Cancel reading** or a read failure keeps those rows. Selection
survives only for an unchanged reference at the same exact occurrence. Saved
Person, Family, Event and Place changes refresh their dependent display; stale
record actions retire immediately. An unavailable linked Event or child remains
visible with its recorded reference, and I can open the owner, remove the
reference or change its order. Missing Family-list entries are explained without
inventing references. Closing or replacing the tree clears the private reading.

Native Birth/Death and marriage fallbacks, date/age arithmetic, all original
columns, sort keys, column preferences, registrations, placement and height
remain. Native database reads, per-row formatting and final table attachment
must return before cancellation takes effect. Cancelling an owner draft does
not undo a Person, Event, Citation or Note separately saved in its own editor.

Authoring and recovering custom filters
--------------------------------------

I open the original Custom Filter Editor from native lists, saved searches or
sidebars. Each definition is a detached draft: adding, editing, deleting or
reordering rules changes that draft. **Cancel** leaves the original intact.
Editing a rule preserves its position; **Move rule up/down** changes saved
order. **OK** requires a unique non-empty trimmed name in that record type.
Add-on classes/widgets, arguments, regex/case flags and inversion remain.
A legacy sequential definition requires my explicit supported-operator choice.

Accepting saves the complete shared library immediately. A rename updates only
declared filter-reference arguments, including other record types and native
relationship rules. Deletion shows the complete dependent-definition inventory
before removing anything; cycles terminate. Tree records are not deleted.

Incomplete loads protect the existing file until I restore missing rules or
repair their definitions and use **Reload library**. Failed saves retain
accepted definitions and dependency changes in the window. **Save retained
changes** retries after a destination repair; **Save draft copy…** keeps a
separate XML library. The definition window's copy includes its current draft.
Reload asks before replacing retained changes, requires open definition drafts
to close, and replaces them only after a complete read. A newer saved file is
not silently overwritten; draft copies support manual conflict reconciliation.
Rule parameters retain significant spaces, tabs and line breaks.

**Test** uses native evaluation for all eleven record types, including DNA Tests
and Matches. Native preparation/evaluation must return before the independent
reader opens. **Cancel reading** stops bounded row preparation; only complete
tables are published. Earlier independent result windows survive a failed Test.
I search, sort and select exact rows by keyboard, read literal names and IDs,
and use **Open record** for the original editor and its read-only safeguards.
Saved-record/display changes retire stale opening actions while captured rows
remain readable. Closing or replacing the original tree clears private results.
Shared definitions and tree-owned Test results have separate lifetimes.

Correcting native input-data findings
------------------------------------

**Clean input data** retains separate Person and Place tables, Help and Close.
**Refresh complete findings** reads every original field; **Cancel reading**
keeps the previous complete results. Tables are searchable, sortable and
keyboard-selectable. Each row names its exact field and stored literal value.
The selectable detail shows the previous captured value and current saved value
inside brackets so leading/trailing spaces remain visible.

Person findings cover primary given name, primary surname, differently valued
additional primary-Name surname components and primary **group as**. Alternate
Name records are outside the original scan. Place findings cover main name,
latitude and longitude: whitespace, comma, the original Unicode dash-character
set and native coordinate-format interpretation. Longitude diagnostics use the
actual longitude; character codes identify the literal unsupported characters.

**Open exact native editor**, double-click or keyboard activation opens the
captured Person or Place on its original tree, retaining full editor fields,
read-only safeguards and normal editor Save/Undo. Corrections are manual; this
reader does not trim, convert coordinates or save records automatically.

Saved Person/Place edits request one complete replacement. The next complete
scan shows remaining findings, resolved fields with fresh saved values and new
findings, retaining surviving exact selection. A removed owner/field is
distinguished from a confirmed value correction. Cancelled/failed reads retain
the last complete result. Saved changes retire stale editor actions; closing or
replacing the original tree clears captured private values and resolution history.

Reviewing extracted Name information
-----------------------------------

**Extract Information from Names** keeps editable prefix, splitting-connector
and non-splitting-connector lists. The original regex-fragment meaning remains.
**Read complete proposals** analyses primary Names only, retaining the original
title-before-nickname-before-given-name-prefix detection and independent
compound detection. I can correct an invalid expression and read again.
**Cancel reading** retains my earlier complete proposals and marks;
**Cancel / close** accepts no changes.

Every nickname, title, given-name prefix and compound action starts selected.
The original literal extracted values and compound component lists remain
visible. I mark actions by mouse or Space and select an exact Person row to read
all primary-Name fields before and after the **combined selected result**.
Native action order is nickname, title, given-name prefix, then compound
replacement. A selected compound replacement can supersede a selected surname
prefix edit. Every surname component is retained during analysis, including
components after an extracted component; alternate Names remain unchanged.
**Open exact Person** retains the full native editor.

**Accept reviewed changes and close** freshly compares every saved Person,
proposal and extraction setting before the original native batch. All original
candidate commit visits remain, including candidates whose actions are all
unmarked. Ordinary Undo remains unavailable. A failed batch retains its
attempted/returned commit counts without claiming rollback. Saved changes with
a display or completion-callback failure remain saved; I do not repeat the
batch to refresh a view. Closing/replacing the tree erases private proposals.

Reviewing family-name capitalisation
-----------------------------------

**Fix Capitalization of Family Names** retains the original surname-catalogue
groups, discovery order, selected-by-default choices and original/proposed
capitalisation columns. Its complete table also lists every affected primary
and alternate Name. A mark belongs to the original surname group; changing it
on any occurrence changes that group's mark on every occurrence.

The catalogue and application use different native surname scopes. Application
matches a Name's joined non-patronymic/non-matronymic surname key to the selected
catalogue strings. Once it matches, the original rules capitalise every surname
component, including patronymic components. The exact Name reader shows that
actual scope and all before/after component fields. Blank or whitespace-only
components are retained. Prefix, hyphen and Python capitalisation rules remain.

Complete proposal reading is cancellable, keeps prior marks and restores
surviving exact selection. **Open exact Person**, fresh complete comparison,
the original one-commit-per-matching-Person batch, Help, Cancel, Accept-and-close
and saved window geometry remain. Batch, rebuild and callback outcomes use the
same recovery distinctions as extraction. Native tree changes clear private
results; saved Person changes retire stale actions until a complete reread.

Reviewing Reorder Gramps IDs
---------------------------

**Reorder Gramps IDs** retains every original Active, Format, Change, Start,
Step and Keep control and their global toggles. **Preview changes** opens an
independent complete inventory with searchable, sortable before/after IDs and
keyboard selection. Reading does not change records, preferences or live
allocator counters. **Cancel reading** keeps the previous complete inventory.
Exceptional-ID questions, including each namespace's apply-to-rest decision,
are collected before writing. The selected row explains those choices and
every original commit visit; **Open exact record** uses its native editor.

**Apply reviewed ID batches** freshly compares the complete inventory and all
options before writing the original separate namespace batches. Duplicate
final IDs produced by options are explained and must be resolved before Apply.
These native batches have no ordinary Undo. If a namespace fails, earlier
completed namespaces remain saved and the failed namespace's state is uncertain;
the retained outcome reports attempted/returned commit calls and its live
allocator counter. I close the tool and inspect/reopen the tree before further
renumbering. A display rebuild failure does not require repeating the writes.

Prefix preferences are saved after successful ID batches, including format
edits to inactive categories. If that save fails, **Retry prefix preferences
only** repeats no ID writes. It is disabled if newer prefix preferences or
database prefixes have intervened; I reconcile those in Preferences. Closing
or replacing the original tree clears private inventories and decisions.

Custom backends which override the native allocation contract retain **Use
original custom-backend operation**. Its warning distinguishes the captured
inventory from an unsupported before/after prediction and defaults to Cancel.
Explicit acceptance runs the original backend methods and exceptional-ID
questions with the original batch semantics.

Reading exact immediate-family occurrences
-----------------------------------------

The original **Relatives** Research Widget retains its clickable summary while reading
a complete replacement. **Refresh relatives** and **Cancel reading/copy** use
the same retained-result controls as the lineage readers. The captured root
remains labelled. Person and Family saves refresh results automatically.

Partner Families retain recorded order and the original partner-slot rule.
Every child reference remains, including repeated children. Parent Families
retain recorded order with mother before father, including alternate and
non-biological Families. Original numbering, relationship labels, **Not known**
partners and **Unknown** parents remain. Missing saved records are explained.

Clicking an original summary name makes that exact Person active; double-click
or right-click opens the native editor. **Exact family occurrences** expands a
keyboard-readable table. I select a row and use **Inspect exact relationship**
for the actual Family occurrence, slot and ChildRef position, relationship
types, privacy and evidence counts. Parent paths list every matching ChildRef
and explain an absent or ambiguous backlink without guessing a relationship.
The reader opens the exact relative, traversed Person or Family in native editors.

Refresh preserves surviving exact table selection, collapsed child branches
and same-root reading position. Saved/root changes retire stale opening actions;
captured details remain readable. Closing or replacing the original tree clears
summary names, links, table rows and independent readers. Original registration,
navigation group, placement and absence of custom options remain.

Reading exact Ancestor and Descendant paths
------------------------------------------

The original **Ancestors** and **Descendants** Research Widgets retain a complete tree
while reading its replacement. **Refresh lineage** reads saved records;
**Cancel reading/copy** keeps the previous complete tree. The captured root is
labelled separately from the currently active Person. Automatic Person, Family,
Event, name/date-format and Ancestor-depth changes request a replacement.

I sort the original **Name** or **Birth** columns, expand or collapse branches
and select rows by keyboard. Refresh preserves surviving exact-path selection
and collapsed branches for the same root. Each repeated Person appearance is a
separate lineage occurrence. A cycle's closing edge is visible and stops only
that branch. Missing Person, Family and Event references are explained rather
than replaced with guessed relationships.

**Inspect exact relationship** opens an independent selectable reading of the
actual traversed Family and ChildRef position, literal maternal/paternal
relationships, reference privacy and evidence counts. Descendants includes every
partner Family and ChildRef in recorded order, including non-biological and
repeated references, with no silent generation limit. Ancestors uses only the
main parent Family, father before mother, and the original global generation
depth with the root at generation 1. Its reader lists every matching ChildRef;
an absent ChildRef does not imply a biological relationship.

**Edit Person**, double-click and keyboard row activation retain the full native
Person editor. **Make Person active** navigates in this Research Widget's native group.
The occurrence reader also opens the exact traversed Person, Family and native
preferred or fallback Birth/Death Events. Saved/root/depth changes retire stale
record actions while captured details remain readable. Closing or replacing the
original tree erases private readings and closes independent readers.

**Copy all** retains the original indented Name/Birth format and includes
collapsed branches in displayed sort order. Preparation is cancellable and
changes the clipboard only after every captured row is ready. Cancelling keeps
the previous clipboard. Each attached or detached instance retains its own
results, normal placement and existing registration/settings.

Reading the occurrences behind Statistics
----------------------------------------

The **Statistics** Research Widget retains a complete summary while **Refresh
Statistics** reads its replacement. **Cancel reading** keeps my previous
complete counts. I select a statistic by keyboard and choose **Inspect counted
occurrences** to open an independent reader with literal record names, IDs and
the exact counted slots. Saved changes refresh the summary automatically.

The occurrence explanation distinguishes people from repeated Media references
and missing Name components. A missing first name counts its Name once; otherwise
each missing surname component counts separately. Primary and alternate Names
remain included. Birth-date counts use the preferred Birth Event and its native
displayed date. Disconnected people use the original main-parent/partner-Family
criterion. All four gender categories remain.

Media sizes count each Media record's resolved file separately, even if two
records point to the same file. The reader shows stored and resolved paths,
captured bytes or the native file-read failure. The total retains decimal MB
and the original **less than 1** display. External file changes require Refresh.
Unique surnames retain the native literal surname-list count; the original
report's Name group-name count is a different calculation.

**Open Person**, **Open Family**, **Open Media** and **Open supporting Birth
Event** target exact saved handles through their full native editors. Saved or
display changes retire stale actions while captured explanations remain
readable. Closing or replacing the tree clears private results and readers.
**Original current-data report** and the expandable original summary retain
every original quick report; those reports recompute current data. Each attached
or detached instance keeps its own reading state and normal placement.

Reading the observations behind Age Stats
----------------------------------------

The **Age Stats** Research Widget reads the entire open tree and keeps its lifespan,
father-child and mother-child distributions. Automatic saved-record updates and
**Refresh Age Stats** prepare a complete replacement while my previous complete
charts, statistics and readers remain inspectable. **Cancel reading** stops the
replacement without erasing those results. A blocking query must return before
the read can stop. Saved Person, Family or Event changes and name-display changes
prevent a mixed-state calculation from replacing the previous result.

Each chart has a keyboard-accessible bucket table with counted occurrences and
percentages. **Read counted occurrences** or row activation opens an independent
reader for that exact captured bucket. Parent buckets count parent-child
occurrences: the same parent can appear several times for different children.
Rows retain every occurrence, rather than reducing the bucket to unique people.
The reader shows the child, parent, selected biological Family slot, first
matching ChildRef position and the exact preferred Birth/Death Events and dates
used by the native calculation. Its full explanation is selectable.

**Open Person/child**, **Open parent**, **Open Family** and the supporting Event
buttons open the exact saved records in their full native editors. Saved or
setting changes retire these actions; the captured explanation remains readable.
I refresh Age Stats and open a bucket from the new result to inspect current
records. Closing or replacing the tree erases private results and closes the
occurrence readers. Each attached or detached Research Widget instance keeps its own
results and original settings.

The calculation still uses preferred valid Birth/Death dates and native Date
subtraction, counting non-negative whole-year differences. Mother and father
slots are selected independently in parent-family order; a later qualifying
biological slot replaces an earlier one. A missing matching ChildRef contributes
no inferred biological relationship and is reported. Maximum settings create
five-year overflow buckets; they do not exclude observations from minimum,
average, median, maximum or total statistics. The original upper-middle median
convention remains.

Histogram double-click retains the original Person quick report. The bucket
table offers the same report through **Original Person quick report**, preserving
the native handle list and repeated-parent meaning. Sorting a table changes only
its reading order. Replacement charts retain surviving exact bucket selections
and table sorting. No calculation or occurrence reader changes a saved record.

Reviewing native Event-reference order
-------------------------------------

**Sort Events** retains the original Person filter, centre Person, Date/Type/ID/
Description/Place sort methods, descending choice and family-Event inclusion.
**Preview Event order** prepares a complete plan before changing any records.
The original native filter runs first; subsequent owner and Event-reference
reads offer **Cancel** between operations. A blocking filter or query must return
before cancellation takes effect. Failed or cancelled replacement reads retain
the previous complete plan for inspection.

The review lists each Person visit followed by each Family visit in the native
processing sequence. Families shared by selected people can appear more than
once. Those visits remain separate because descending order reverses references
with equal sort keys too; a repeated visit can reverse them again. Sorting the
review table does not change the proposed processing sequence.

Selecting an owner shows every Event-reference occurrence, including repeated
equal references, with its incoming and proposed positions, Event ID, type, role,
date, Place and full description. Selecting a reference exposes its literal
values, privacy and evidence/attribute counts. Person reviews also show the
resulting primary Birth and Death positions. The native rule selects the first
primary Birth/Death reference after each Person reorder.

**Open selected owner** or owner-row activation opens the exact native Person or
Family editor. **Open selected Event** or Event-row activation opens the shared
Event. I edit participation roles, privacy, notes, attributes and citations in
the owner editor. The tool changes reference order and native Person Birth/Death
indices; it leaves the referenced Event records and all reference content intact.

Changed saved records, display settings, filter definitions or sort options
retire Apply and record actions until another preview. Built-in filter choices
survive centre-Person changes; custom filters retain their exact identity or a
unique surviving name. A removed filter asks me to choose the intended filter.
A completed replacement retains sorting and surviving exact owner-visit and
reference selections. Previous plans remain readable after interruption or Apply.
Closing or replacing the tree clears the private plan and closes the tool.

**Apply reviewed order** first reads and compares the complete fresh plan. An
interrupted or changed plan saves nothing. The original batch write clears Undo
history, including an empty plan or one with no effective order changes. It
saves every reviewed native visit in the original sequence. The result reports
Person and Family visit counts, distinguishing a saved batch from a failed
display refresh or tool-choice save. I do not repeat Apply to refresh the view
or save settings. Batch failure retains the review for inspection and asks for
a new preview; I inspect saved owners before trying again.

Reviewing native Event-type changes
----------------------------------

**Change Event Types** keeps the original and new type choices, including freely
entered custom types. **Preview affected Events** reads every Event whose stored
type matches the original choice exactly. Standard translated names use their
native stored type; custom names retain case and whitespace. The preview includes
shared and unreferenced Events, with full descriptions, dates, Places and both
type labels. Selecting a row exposes its literal values; **Open selected Event**
or row activation opens that exact Event in the full native editor.

Reads offer **Cancel** between native Event operations. A blocking query must
finish before cancellation takes effect. My previous complete preview remains
inspectable during replacement, cancellation or failure. A completed replacement
retains sorting and a surviving exact Event selection. Changed saved Events,
Places, Place display or type choices require another complete preview before
**Apply reviewed change**. Closing or replacing the tree clears private rows and
retires the tool.

Apply first reads a fresh complete affected-Event inventory and compares it with
the reviewed records. Cancelling this read saves nothing. A changed inventory
requires a new preview. The write retains the original non-undoable batch and
clears Undo history. The preview explicitly explains that zero matches still
consume Undo history, and identical stored types still save all matching Events
through that batch. The existing native warning remains in place.

The batch changes only the shared Event type. It retains Event handles and every
other field, Person/Family reference, role and reference-owned privacy or evidence.
It does not remove old custom names from the saved type vocabulary. The saved
record count remains visible after Apply. A failed display refresh or failure to
save the tool choices is reported alongside that outcome; I do not repeat Apply
to refresh a view or save settings. The command-line options and result messages
retain their original meanings.

Reading native individual Event comparisons
-------------------------------------------

**Compare Individual Events** retains the original Person filters and filter
editor. The filter dialog restores its saved choice; an unavailable choice asks
me to select the intended filter. Editing filters retains the exact surviving
filter or its unique name, rather than silently choosing the first filter.

**Apply** reads a complete comparison in a new independent result window. Existing
comparisons remain available. **Refresh comparison** reads a replacement for one
result using the current surviving definition of its captured filter. Reads
offer **Cancel** between native Person, Event-reference and display-row operations.
The native filter and any blocking query must return before cancellation takes
effect. A cancelled or failed replacement retains the earlier complete table;
no matches also retain it. Saved-record, display or filter-dependency changes
prevent a mixed-context replacement from appearing.

Columns retain the native Event-type names ranked by reference frequency. Every
Person's references retain their original order and multiplicity. Successive
references of each type form continuation rows, with the Person name and ID
blank in the table after the first row. This pairs cells by type; it does not
mean the cells describe one shared Event occurrence. Native formatted dates,
separate date sorting, Place display and initial surname ordering remain.

Selecting any row exposes its exact Person owner even on a continuation row.
The reference reader shows each cell's full date, Place, role, Event ID and
original Person-reference position. **Open Person** opens that Person's native
editor; **Open selected Event** opens the exact shared Event. I use the Person
editor to change its Event reference, including its role, privacy or evidence.
Activating an Event cell opens that exact Event; activating a Person/ID cell
opens its owner. Refreshing retains an exact surviving row and its sort choice,
including date sorting for the same Event type.

The captured filter, tool-local saved-record revision, Person count and row count
remain visible while reading or inspecting old results. Saved changes retire
record actions and export until refresh. Closing or replacing the tree erases
private comparisons and cancels their pending export decisions.

**Write table** retains the original ODS columns, researcher metadata and captured
native row order. Sorting the displayed table does not change that export order.
Replacement confirmation names the effective filename, including the writer's
``.ods`` suffix. The output is prepared beside that destination and replaces it
only after writing finishes and the captured result is still current. A failed
write preserves the previous destination and complete comparison so I can
choose a destination and retry.

Reviewing native research heuristics
-----------------------------------

**Data Verification** keeps every original research rule, threshold and option,
including estimated ages and invalid-date reporting. These heuristics identify
possible issues for my review; they do not repair records or establish genealogy
conclusions. The command-line report retains its original output.

**Run** prepares a complete replacement in bounded native reads. The progress
dialog offers **Cancel** between records and cache reads. A blocking native
query or individual rule must finish before cancellation can take effect. My
previous complete findings remain inspectable during the read, with their mark
draft temporarily frozen. A cancellation, read failure, saved-record change or
changed option leaves that previous review intact. Another **Run** starts a fresh
read with the current options.

Completed replacement findings retain sorting, expanded message groups, the
Hide marked choice and a surviving exact selected finding. Grouping still uses
the full native finding message, including parameterised warnings. Selecting a
finding shows its full literal message, name, ID, native rule identity, tool-local
saved-record revision and captured option values. **Show record** navigates to
the exact saved Person or Family handle; **Edit record**, double-click or keyboard
activation opens the original native editor. Activating a group expands or
collapses that group. Saved Person, Family, Event or name-display changes retire
record actions until I run another complete review.

Marks, Mark all, Unmark all, Invert and Hide marked retain their existing research
meaning. **Save marks** writes the marked finding leaves using their exact handle
and parameterised rule identity to the original tree-specific mark file. The
write replaces that file only after the new file is complete, preserving the
previous file on failure. An explicit close with a failed save leaves the review
open for retry. **Close without saving marks** discards my in-session draft and
preserves the saved file. An unreadable previous mark file is retained and is
not overwritten.

Closing or replacing the tree clears private findings, names, handles and mark
drafts and retires the tool; I reopen it in the intended tree. Research rules
and temporary handle caches run on the native GTK thread and are released when
each read finishes or stops.

Reading native relationship results
----------------------------------

**Relationship Calculator** retains the Person selected when I open the tool as
its anchor. Selecting another Person coalesces rapid chooser changes before one
native calculation. **Recalculate** reads both exact saved Persons again. The
native calculation remains blocking once it starts; queuing it does not make
that calculation cancellable.

Complete results retain the original relationship direction, translated terms,
ordering, every parent family and non-birth relationships. The result identifies
both Persons by name and Gramps ID, the tool-local saved-record revision and the
configured search depth. Native traversal warnings remain visible; a warning
with no relationship does not become an unqualified claim that the people are
unrelated.

Every returned common-ancestor occurrence has an exact selectable row, including
repeated appearances and different Persons with the same name. **Open selected
ancestor**, **Open anchor Person** and **Open compared Person** use the saved
handles of the displayed result and the original native editors. The full prose
and selected ancestor values remain selectable. **Copy result** includes the
captured context and a freshness note when the retained result is outdated.

A queued or failed replacement retains the previous complete result. Saved
Person, Family or name-display changes, or a changed depth setting, retire
result actions until recalculation. The Person chooser refreshes after saved
Person changes and retains a surviving exact selection. Opening another Person
does not replace the anchor. Closing or replacing the tree erases private result
text, ancestor handles and the old chooser; I reopen the tool in the intended
tree. No relationship record is changed by calculation.

Reviewing native media operations without blocking a folder scan
---------------------------------------------------------------

**Media Manager** retains its original substring replacement, relative-to-absolute,
absolute-to-relative and unregistered-image operations. The confirmation page
reads a complete replacement in bounded slices and offers **Cancel reading** and
**Refresh review**. My previous complete rows remain inspectable during a new
read. A completed replacement retains sorting and any exact selected row that
survives; the selected row's full literal values are selectable below the table.

Cancelling, leaving the review page or a failed read saves nothing and disables
**Apply** until another complete review. Saved media, the selected operation,
substring settings and the media base path must still match the read. Closing
or replacing the tree clears private paths and retires this tool; I reopen it in
the intended tree. A blocking native query, directory enumeration or file read
must return before cancellation can take effect.

Adding unregistered images reads the existing media inventory and recursively
scans its referenced directories using the original image-type, ordering and
file-signature rules. Scan errors remain visible and disable **Apply**. Selecting
**Apply** performs a fresh cancellable inventory/file comparison before saving;
changed candidates require a new review. Cancelling that comparison adds no
records. The original batch transaction runs only after the comparison finishes
and does not dispatch GTK progress events while writing. This retains the
tool's existing batch behaviour; it does not introduce native Undo.

All these operations modify Gramps database records only. Original files remain
at their existing locations. A saved operation whose view refresh fails is
reported separately from a failed or rejected operation.

Keeping separate native chart reading tasks
------------------------------------------

I can pin a Person in the native ancestor, descendant, two-way fan chart or
Pedigree view, then continue in another task. Each task keeps its own **Chart**
or **Text** choice, literal search text, selected exact path occurrence,
expanded text rows and reader/canvas scroll position for the open-tree session.
Repeated appearances of the same Person stay separate path occurrences.

Returning to **Text** reads the current displayed native layout before restoring
the saved selection. A removed or hidden occurrence leaves the selection empty
and explains why I need to choose another path. A cancelled or failed read keeps
the prior complete text available for inspection with its actions retired.
Switching tasks, including two tasks for the same Person, prevents a late read or
scroll callback from restoring a different task's context.

Restoration changes reading controls only. Native chart settings and branch
layout remain controlled by the original view; editing, focusing, copying and
branch changes require their existing explicit actions. These contexts are
memory-only and clear when the tree closes. If a context exceeds the existing
session draft limits, Gramps explains that no snapshot was saved and retains
the current controls.

Reviewing native descendant loops
--------------------------------

**Find database loop** reads every Person root in the native order, following
recorded families and child-reference order. The read uses explicit descendant
paths, so deep families do not consume Python recursion depth. Native loop review
groups start at a repeated child's closing edge and then show the rest of its path.
Loop group numbers retain that review meaning; they are not a distinct-cycle count.

The progress dialog offers **Cancel** between reads. **Find again** starts a new
complete same-tree search while retaining my previous results. A failed or
cancelled replacement does not publish incomplete loop paths. A complete
replacement retains the selected exact path occurrence when it survives.

Every row retains the Family actually traversed for that parent/child edge,
including when multiple families link the same people. Activating a row opens
that exact native Family editor. Saved Person/Family changes or a name-display
change require a new complete read before replacement results can appear.
Existing results remain inspectable. Closing or replacing the tree clears their
private names and handles; I reopen the tool in the intended tree. One blocking
native read must return before cancellation can take effect.

Finding people outside the selected person's native family links
--------------------------------------------------------------

**Not Related** follows the originally selected Person's spouse, parent, sibling
and child links through every recorded family. Changing the active Person later
does not change that search anchor. All original relationship types, surname
groups, sorting and multiple Person selection remain available.

Discovery offers **Cancel** between native reads. It completes the related set,
then its complement, then the display rows before replacing my results. **Find
again** runs the same anchored search. A cancelled or failed replacement retains
the previous complete review; a successful replacement retains sorting and
surviving selected people. One blocking native query must return before
cancellation takes effect.

Activating a result opens its exact recorded main parent Family when available,
as in the original tool. **Open person** opens that exact Person directly and
**Open parent family** opens the captured Family. These actions use saved handles
even when a public ID changes. After saved records change, existing rows remain
inspectable, but I run **Find again** before assigning another tag.

Tagging selected people uses one native transaction and retains Undo. Tag names
and native priorities keep their existing meaning. The write itself is not
cancellable; it avoids processing GTK events during the transaction. A saved tag
assignment remains saved even if its display could not refresh. If the native
transaction does not finish cleanly, I inspect the saved records before trying
again. Closing or replacing the tree clears private results and retires the tool;
I reopen it in the intended tree before searching again.

Reviewing selected preference defaults
-------------------------------------

In **Preferences**, I can use **Review category defaults…** in Data, General,
Text, Limits, Import, Warnings and Appearance. The review lists supported,
available controls whose current values differ from their defaults. I select
individual settings or use **Select all**, then choose **Restore selected
defaults**. Closing the review without applying leaves the settings unchanged.

The list shows the original control label, current value, default and result.
Selecting a row shows its full plain text and exact setting key below the list.
Drop-down options show their native label and stored value. Settings that require
a restart still have that requirement. Applying uses the existing controls, so
toolbar updates, dependent controls and native observers keep their original
behaviour. A changed control, option list, value or default requires a fresh review.
If a batch stops, earlier changes remain and its results identify where it stopped.

Paths, credentials, account/provider connections, database settings and custom
name/place format definitions keep their specialised controls. Graph colours and
genealogical symbols retain their existing dedicated reset reviews. Unavailable
controls and unfinished input do not become actionable resets.

Saving application and view settings
-----------------------------------

Closing **Preferences** saves application settings. Closing a native View
configuration saves that exact View's settings as well as application preferences
and window placement. The complete settings file is staged before replacement;
unknown add-on settings, native default markers and existing file permissions
are retained.

If saving fails, my current settings remain active in this session and the same
window keeps its controls. **Retry saving settings** retries the file save without
replaying applied resets or control changes. **Close with session settings**
deliberately closes without treating an unsuccessful save as persistent. A
successful save of one configuration is retained even if another configuration
could not be saved. A changed View owner never receives another owner's settings.

Reading native fan charts with the keyboard
------------------------------------------

In **Fan Chart**, **Descendant Fan Chart** and **2-Way Fan Chart**, I can choose
**Text** beside **Chart** to read the current displayed paths. The text follows
the existing chart layout: repeated people remain separate occurrences, hidden
sectors remain hidden, and partner sectors retain their exact family even when
no partner is recorded. Ancestor paths use the native first parent family;
the Descendant Fan Chart's parent ring includes its recorded distinct parents
across all parent families. The 2-Way chart shows the focal person once.

I use the arrow keys to select and expand text paths. Selecting a path displays
its complete relationship context without changing my focal person. **Focus
person** deliberately changes the chart through normal navigation history.
**Edit person** and **Edit family** open the original full editors; a family
action refers to the displayed family context, rather than a guessed partner.
Editing stays unavailable in a read-only tree. With focus on the paths, ``e``
opens the person editor and ``f`` opens the family editor. ``Ctrl+F`` moves focus
to the search entry, where I can find a literal name, displayed ID or context.
The ID column follows the chart's existing show-ID setting.

**Expand branch** applies the chart's native sector expansion. **Restore sibling
sectors** returns an expanded sector to its native normal state. Root and ring
sectors do not gain a branch action. More-generation messages describe the
chart's existing depth indicator; I change depth through the original view
configuration. People outside the chart filter remain in the text with their
filter context, matching the chart's retained sectors.

Text reading runs in bounded batches. **Cancel reading** retains the last
complete inventory for inspection, with record actions disabled until **Refresh
text** completes. A saved record or chart change refreshes visible text; no
partial inventory becomes actionable. Closing or replacing my tree clears its
private chart text. Switching between Chart and Text retains the focal person,
rotation, translation, expanded sectors, configured generations and all native
chart options. Printing and saving still use the original Cairo chart.

Reading and completing native Pedigree paths
-------------------------------------------

In **Pedigree**, I can choose **Text** to read the exact slots displayed by my
current Standard, Compact or Expanded layout. This retains repeated ancestor
occurrences and the native first parent family. Displayed unknown-person slots
remain unknown; the text does not create people or extend the chart depth. The
native unknown-people setting and effective layout depth determine which slots
appear. Each occurrence keeps its own path, public ID and family context.

Selecting a person shows the original plain Person summary beside the path.
**Focus person** uses normal native navigation history, while **Edit person**
opens the complete Person editor. **Edit parent family** refers to that person's
own displayed parent family. **Edit relationship family** refers to the exact
child's family joining that occurrence to the preceding path. The text shows
the actual recorded father/mother ChildRef relationship type, including custom
types; it does not infer that every non-birth link is adopted. Marriage text
follows the existing marriage-display setting and native formatter.

For a displayed missing parent with an existing child, **Add / edit parents**
opens the native family editor for the child's displayed parent family. If no
family is recorded in that layout, it opens the original new-family draft with
the child attached. I complete and save the draft explicitly in the full native
editor. Empty Compact slots without a displayed child do not offer this action.
Read-only trees retain reading, navigation and explicit **Copy person** / **Copy
parent family** actions, with editing and parent authoring unavailable.

The same search, arrow-key reading and ``e`` / ``f`` editor shortcuts apply.
Switching Chart/Text retains my native scroll position, focal person, layout,
depth, direction, images, tags and marriage options. Saved changes retire old
actions before replacement; cancelled or failed text reading retains only the
previous complete inventory for inspection. Closing or replacing the tree clears
its private paths. The original chart cards, connection menus, navigation arrows
and settings remain available in Chart.

Package and import handling
--------------------------

When I export a native Gramps package, included media receives portable names
inside its ``media`` directory. This also works for media stored outside my
configured base directory. My source records and original files retain their
paths. Missing native-package media retains a reference to its original
location.

When I import a package, unsafe paths, symbolic links and special files are
rejected before its contents are written. Older package hard links to earlier
regular members are imported as independent file copies. Included media is
linked to the extracted files, preserving my tree's existing media base and
unrelated media links. If I have a package containing symbolic links, I
recreate it using this version's native exporter, which stores the linked
media contents.

On the development branch, unfiltered native packages also preserve DNA-test
and DNA-match records. Filtered exports of trees containing DNA records stop
with an error while native DNA filtering remains unsupported. My previous
package is retained.

Malformed vCard properties, cyclic Pro-Gen memo records and missing Pro-Gen
definitions no longer leave these import operations in an endless loop. XML
progress estimation uses bounded reads; unusually large input can be imported
without an advance line-count estimate.

Local import review
-------------------

When I import a local file into the current or a new family tree, Gramps shows a
review with the selected file, importer and destination before the importer
runs. Gramps XML and GEDCOM receive bounded structural counts. GEDCOM review
also flags repeated record identifiers within that file; it does not compare
them with the destination tree. vCard review counts balanced vCard 3.0
components, which is not a prediction of how many people the importer will
save. GeneWeb review counts only bounded ``fam`` and ``rel`` declaration
markers; it does not validate syntax or predict saved people and families.
Formats without a safe analyzer, and privacy, media availability and
deeper compatibility checks, are marked **Not assessed**. The review does not
run an importer a second time or change the destination tree. For CSV, the
review counts table sections and logical data rows using my configured dialect;
it also shows recognised headings and duplicate-column precedence using the
same translated aliases as the importer, grouped under expandable details for
each section. Unmatched headings are marked as not assessed. The review does
not validate values or predict saved records.
Gramps package review checks its archive structure and reads embedded XML
without extracting package files. Unsafe paths, unsupported entry types or
incomplete scans remain incomplete; media references and availability are not
verified by this review.

When I import a family ``FACT``, a simple value with one non-empty ``TYPE``
and its notes or citations becomes a family attribute. A fact with a date,
place, media, privacy, witness or other event detail becomes a family event,
retaining those details. A date inside a citation remains citation evidence.
Facts with missing, empty or repeated types follow the existing event import
behaviour.

Portable GEDCOM exports
----------------------

When I export to GEDCOM, I receive my ``.ged`` file and a new
``gramps-gedcom-...`` companion folder in the same directory. I keep these
together when moving or sharing my export. The GEDCOM uses relative links to
copies of my selected media files in that folder; my original media files and
family tree stay unchanged.

The companion folder also contains ``restore.gpkg``, a native Gramps package
with my selected records and their media. I import this package into Gramps
when I need to restore details that GEDCOM cannot represent, including tags,
custom attributes and media crop rectangles. Other genealogy applications may
not support these native details. My privacy, living-person and selection
filters apply to both the GEDCOM and its recovery package.

GEDCOM export and import are explicit file operations. Gramps does not
automatically synchronize a GEDCOM with an open tree or with a separately
designated master file. I review and apply any paired-tree changes through the
workflow that owns those records; exporting a file does not update another
tree or establish that both copies match.

The optional Gramps AI Desktop Plugin provides a separate reviewed, scoped
master-sync operation for an explicitly paired GEDCOM. It applies only the
accepted record changes supplied by that workflow; it does not watch the tree
or automatically mirror arbitrary edits. I inspect its preview and transaction
receipt before treating the paired records as synchronized.

An export fails if a selected media file is missing, unreadable, changes during
copying or is only a remote URL. I store remote media locally and correct
missing links before exporting. A failed export leaves my previous GEDCOM
intact. Each successful export uses a new companion folder, so previous media
copies are preserved. This requires space for both the portable media copies
and the native recovery package.

My recovery package preserves the exported family-tree data; it does not back
up my application preferences, installed add-ons or undo history.

On the development branch, unfiltered native recovery also preserves DNA-test
and DNA-match records. Filtered exports of trees containing DNA records stop
with an error while native DNA filtering remains unsupported. My previous
export is retained.

Installing and updating add-ons
------------------------------

In **Add-on Manager**, **Install** and **Update** prepare the complete declared
dependency chain before extracting the selected archive. I review missing or
cyclic dependencies in **Last installation or update**. An existing registered
dependency keeps its native plug-in identity. A missing dependency uses the same
catalogue where possible; ambiguous matches identify the enabled projects so I
can correct them and choose **Refresh**.

The **Allow Gramps to install required Python modules** setting
applies to every dependency. Missing external programs and GObject libraries
need separate system preparation. A failure stops the current operation and
retains selectable local details and completed steps. **Retry last operation**
and the entry's **Retry** repeat the captured selection only when I choose them.
Completed module or dependency installations remain; retry does not undo them.
If the catalogue entry changes, I refresh and review its current Install or
Update action before proceeding.

I read separate outcomes for extracted files, accepted registration and a module
loaded in the current session. An update whose code or dependency is already
cached requires restarting Gramps before using that version.
Add-on Manager does not reload unrelated code automatically. The last operation
details remain available across catalogue refresh and retire when I close the
manager.

The available-updates window shows each entry's **Project**, offered version
and **Outcome**. I select a row to read its exact catalogue, archive and complete
operation details. I choose one release for each plug-in ID when projects offer
competing versions. **Install Selected Addons** uses the same dependency
preparation as Add-on Manager.

A cancelled batch keeps untouched selected entries pending and retains completed
dependency steps. Independent selected entries can complete when another entry
fails; an entry sharing its failed dependency waits for explicit retry. **Retry
Selected** processes unfinished selected entries and skips completed archive
steps whose registration is still exact. The window remains open for review.
New Views and cached updates identify the required application restart.

**Refresh catalogue** retains update selections and outcomes. If an offered
entry has changed, I use **Open Add-on Manager** to review its current release.
In Add-on Manager, Refresh retains the previous complete catalogue, selection
and operation details while retrieval is pending or fails. Successful refresh
preserves the surviving selection and scroll position. Closing either window
retires its local operation readings.

Keyboard shortcuts
------------------

In **Plugin status**, I inspect **Registered Plugins**, **Loaded Plugins** and
**Registration decisions** separately. **Read diagnostic** opens the complete
captured local reading; Return opens a selected load or registration decision.
Unavailable dependencies retain their details. **Refresh status reading** reads
current metadata without loading or reloading add-on code. A failed read keeps
the previous complete lists and a surviving exact selection is retained.

A catalogue issue's **Open Plugin status** takes me to that exact decision,
including a retained earlier decision when the registry has changed. The original
Hide/Unhide, expert Load/Edit and explicit Reload actions remain available for
their proper registrations. Changed registrations require a fresh reading before
those expert actions; rejected same-ID versions never act on replacement code.
Closing or cancelling the dialog does not reload code.

The local diagnostic reader is read-only. **Create report draft** opens a separate
report whose default overview includes severity, exception type and native call
sites. Raw messages, plugin names, paths and full diagnostics remain excluded
until I deliberately include and review them. Creating the draft does not send
it. Closing the status window also closes its owned diagnostic readers.

When an online Help link cannot be opened, I can read its exact target, copy
the link or retry opening it. The desktop accepting a browser request does not
confirm that the page loaded. Closing the recovery dialog returns me to the
original native control. Absolute add-on Help URLs retain their query and
section; native wiki links retain their supported language and manual section.
The Welcome widget identifies the upstream Gramps manual and community resources
separately from Gramps.

I focus a native control and press **Shift+F1** for its local explanation, or
choose **Help → Explain focused control** in the main window. Preference
controls identify application preferences or view/add-on configuration and
offer an expandable setting reference. Date explanations cover incomplete
dates, quality, modifiers, calendar choices, dual dating and text-only wording.
Privacy explanations distinguish the current record or reference flag from
report/export options, access permissions and sharing consent.

The explanation reads supplied control descriptions. It does not read my field
values, save settings, change a date or toggle privacy. Closing it returns focus
to the originating control where that window remains open. **Open native Help**
uses that window's existing Help action when one is available. Controls without
an explanation show local guidance and retain their normal native Help route.

I can use **Shift+F1** from any managed editor field or list. Its explanation
also lists the declared keyboard commands for the enclosing control, including
editor-section navigation and native detail-list actions. Surname lists include
their existing next/previous cell keys. Unavailable commands are labelled;
selection, staged edits and read-only rules still apply. These descriptions do
not run commands or change my key bindings. **Open native Help** uses that same
editor's original button. Closing the editor also closes its explanation.

I open **Help → Key Bindings** to search the application's current keyboard
shortcuts by command or key. The guide includes commands provided by add-ons
and identifies commands that are unavailable in the current context. Opening
the guide does not run a command or change its binding. The command search also
shows the current shortcut beside each matching command.

Local operation activity
------------------------

I open **Help → Local activity** to see import, export and report attempts from
the current tree session. Each row shows its start time, operation, last
supplied numeric progress and reported outcome. Selecting a row explains that
outcome and, for ended operations, its end time and elapsed seconds. The window
can remain open while native progress continues. Existing operation dialogs
retain their progress, cancellation, destination and diagnostic controls.

An importer returning normally does not establish that every input field was
supported or provide itemised counts. Exporter success and report generation
return describe their native results, without an independent output check.
A report whose external viewer failed retains that distinction from generation
failure. Returned operations that reported warnings or errors remain marked
with reported problems. Import and report failures explain the possibility of
partial changes or output before retrying. Reaching 100% does not establish a
successful result.

Activity remains in memory and includes no record names, filenames, arbitrary
progress messages or raw errors. It retains the latest 100 ended operations
and all running operations. **Clear finished activity** forgets ended rows
without changing records, files or undo history. Closing or replacing the tree
clears its activity and prevents late callbacks from populating another tree.
Closing the activity window does not stop work; reopening it does not rerun
anything. Tools, books, providers and add-ons keep their existing activity and
result controls unless they explicitly use this native activity integration.

Starting a local person and evidence
-----------------------------------

In a writable tree with no people, the modern Research Desk offers **Optional
first-person and evidence guide** above my normal Research Widgets. The guide opens
the complete native Person editor. I retain all names, facts, family, privacy,
notes and other native fields. Saving that editor creates the person; cancelling
it leaves the person stage unfinished.

I can then **Create source**, **Choose existing source or citation**, or finish
without attaching evidence. The native source editor retains repositories,
publication details, notes, media and every other field. **Create citation for
this source** opens the full citation editor, including page, date, confidence
and source selection. Source and citation saves are independent of the person
and its evidence links. Selecting existing evidence does not change its data.

**Review attachment to person record** shows the exact saved person, citation
and source before I choose **Attach citation to person**. Cancel is the default.
The scope is the person record itself; a name, fact, event or participation
needs its own evidence attachment. Apply retains existing evidence and does
not add a duplicate link. It uses the native Undo transaction and requires the
reviewed tree and records to remain current. A changed target requires a new
review.

Closing the guide or finishing without an attachment retains every separately
saved object. An open native editor must be saved or cancelled before I close
the guide, so its unfinished input remains with that editor. An unfinished
saved stage can resume through **Continue first-person and evidence guide**
during the same tree session. If the saved person becomes unavailable, I can
explicitly create a replacement in an empty-person tree or choose an existing
person; evidence still needs a fresh review. The guide never substitutes a
different person automatically. Closing or replacing the tree clears the
session stage and retires its callbacks. Normal record creation, imports,
tree management and dashboard configuration remain available.

Shortcuts handled inside individual widgets, such as a rich-text editor, may
not appear in the application guide. Its online reference remains available
for further keyboard guidance.

The reference follows shortcut changes while it is open and announces the
number of matching and registered shortcuts. Refreshing keeps the selected
command when it still exists; if a remap removes that command from the results,
focus returns to the search field.

Named report presets
--------------------

In a report's options dialog, I enter a preset name and choose **Save preset**
to keep the current report options. I select a saved preset and choose
**Load preset** to restore it before generating the report. Saving or loading
a preset does not generate a document or replace the report's last-used
settings. I check the restored destination before choosing **OK** to generate
the report.

Presets retain supported report and document options, including the format,
style, paper, margins, output destination and viewer choice. They are specific
to the report, its option schema and the current family-tree location. Changed
record identities or custom-filter definitions can make a saved preset
inapplicable; I review the current options and save a new preset in that case.
Changing another custom filter can also invalidate a preset because the
custom-filter registry is checked as a whole.

If an add-on uses custom options that cannot be safely restored, its original
controls remain available. An unsuccessful load restores the previous options
where possible. If that restoration also fails, I close and reopen the report
dialog before generating a document.

Reviewing local diagnostics before copying a report
-------------------------------------------------

The **Error Report Assistant** starts with structured error types and native
call sites. I can expand **Inspect original local diagnostics** to read the
original error and recent log messages locally. Expanding this view does not
include its text in the report. The original error remains tied to the error
window even if another error occurs while I review it.

I choose **Include raw error and recent log messages in this report** only when
I want those details copied. I can edit the overview and raw text separately;
switching between them retains each draft. **Reset** restores the currently
selected kind of detail, and **Clear** removes its report text. Raw diagnostics
may contain personal information, tree content, paths or credentials, so I
review and remove anything I do not want to share.

On **System Information**, I select individual software versions and the OS
family. Environment values and detailed system information are excluded by
default. **Include full system information or my edited details** makes its
editable additional text part of the report. Turning it off retains the draft
locally and excludes it from the report. **Clear** deselects all version fields
and clears additional text; **Reset** restores the versions and the currently
chosen detail mode.

The final report shows the exact selected content. **Copy to clipboard** is
explicit, and changed content requires copying again. Opening the tracker does
not submit the report; I paste, review and submit it myself. Original local logs
remain available and are never rewritten by these report choices.

The tracker panel shows the exact upstream Gramps URL and separate opening
feedback. A failed opening keeps my report available with **Retry opening bug
tracker** and **Copy tracker link**. Opening sends only that URL. Copying the
link replaces the clipboard's report text, so I use **Copy to clipboard** again
before pasting my report. Neither opening nor copying submits the report.

Report page previews
--------------------

In the modern desktop, I choose **Generate preview** beside a report's
options to inspect its pages before saving. Native PDF and PostScript previews
currently support **Database Summary**, **Fan Chart**, **Note Link Check
Report**, **Number of Ancestors**, **Ahnentafel**, **Family Group**,
**Descendant Report**, **Detailed Descendant Report**,
**Detailed Ancestral Report**, **End of Line Report**, **Kinship Report** and
**Birthday and Anniversary Report**, **Place Report** and **Tag Report**. Other reports and
formats retain their original options and generation controls and indicate
when a dedicated preview adapter is needed. Recursive previews refuse cyclic
or excessive expansions without producing partial pages. The Detailed
Descendant Report and Detailed Ancestral Report require the built-in Legacy
citation formatter when source details are selected; custom citation formatters
remain available for normal report generation but need their own preview adapter.
The End of Line Report keeps its existing treatment of a loop as an end-of-line
endpoint. If preview traversal or pedigree expansion exceeds its complete-output
limits, Gramps refuses the preview; the normal report action is unchanged.
Kinship previews preserve separate ancestry and descendant paths, so pedigree
collapse across branches remains valid while a cycle on an active path refuses
the complete preview. A translated relationship calculator without a matching
preview adapter is not invoked by preview; it remains available for normal
report generation. Birthday and Anniversary previews retain the selected people
filter and event options; excessive filtered records or relationship/event work
refuse the complete preview, and the shared calculator selection is restored.
Place Report previews support the existing Event and Person centre choices and
selected place list. The preview reads through the same private and living-person
filters as the report and refuses excessive linked-record expansion instead of
showing partial pages.
Database Summary previews preflight the filtered people, alternate names,
person media references and media-file scan. If that work exceeds the preview
limit, Gramps refuses the complete preview before recording pages; ordinary
report generation is unchanged.
Note Link Check previews also count note and link rows before rendering and
refuse excessive output without shortening the report. Internal link status,
external URL text and ordinary report generation retain their existing behavior.
Tag Report previews retain its selected tag and the report's private and
living-person filters. The detached preview bounds all nine record-category
scans and the formatted text in tagged notes before rendering; excessive work
refuses the whole preview. The ordinary report and its settings are unchanged.

I can fit the whole page, fit its width or select a zoom level, then move
between pages. On a narrower window, the preview moves below the same options;
I can scroll the option pane to reach every control. Changing an option or a
record discards the old preview, so I generate it again after a change.

Previewing does not save to my selected destination, open a print dialog or
save my report defaults or change my name and date preferences. **OK** remains
the action that generates the selected output. I can cancel pending pagination;
the report's own calculation may need to finish before the interface responds.

An ancestry cycle or excessive ancestry expansion produces an explicit preview
error. My selected generations are never silently truncated. I can reduce the
Ahnentafel generation limit or use the original report output controls.

Person names, details and attached media
---------------------------------------

In the Person workspace's **Facts** tab, I can inspect my primary name and
each alternate name separately. Each card keeps the recorded name type, date,
given and call names, nicknames, title, suffix, grouping and display/sort formats.
Surname components retain their prefix, origin, connector and primary flag.
Privacy, citations and notes remain attached to the name that owns them.
**Edit this name** opens that exact name through the native Person editor.
**Add alternate name** uses the same native Names tab. I save name changes in
the Person editor; any global surname-grouping change retains its own native
confirmation.

Facts also separates attributes, addresses, internet links and associations.
I can read every address field, including county and phone, and follow evidence
or an associated person through normal record navigation. Recorded paths stay
literal; inspecting a link does not open a website. Each section has an Add
action and each stored item has **Edit this detail**. Equal-looking items remain
separate, and changes to the originating tree or detail list require me to
refresh before using an old action.

Facts also retains recorded LDS ordinances, including their date, status,
temple and literal temple code, linked place/family, privacy and evidence.
My existing hide-LDS preference suppresses an empty section; it does not hide
ordinances already recorded. Add and edit actions use the native ordinance
editor and Person Save.

In **Media**, each attachment has its own numbered card. I can read the stored
path, image region, attachment privacy, citations, notes and attribute evidence.
**New media** and **Use existing media** open the native Person Gallery.
**Edit attachment** selects the exact Gallery reference; **Edit shared media**
opens the reusable Media record. Shared-record changes can affect its other
owners. I save attachment changes with the Person editor, while the shared
Media record is saved separately through its own editor. Cancelling Person
changes does not reverse a shared Media edit already saved.

An unavailable linked media record retains its attachment metadata and Gallery
position. A missing file also keeps its record and attachment details. I can
browse linked evidence in a read-only tree; editing and creation require write
access. Reordering the Gallery retains each attachment exactly once.

Linking, copying and cropping media
----------------------------------

In the modern Media library, I choose **Link file** to create a record for an
existing local file. I review its title and stored path, then apply it once.
The file stays in its original location. Cancel creates no record, and Undo
removes the new record without deleting the file.

The Media toolbar explains which actions are available for my current
selection. Multiple selections remain available for native batch actions, while
Relink, Copy and Portrait crop require one selected media record. Read-only
trees retain browsing, previews and native details. Portrait crop requires an
available local image and a linked reference.

For a selected record, **Copy file** opens **Copy file and use copy**. I choose
a new filename and review the records that will share it. Gramps verifies the
copy before changing the shared record's path. Existing destination files are
never overwritten. My original file, metadata and reference details remain
intact. Undo restores the previous path; the copy stays available for Redo.

**Portrait crop** lets me choose a particular linked record and reference.
Duplicate references are listed separately, and the first image reference on a
person is labelled **Primary portrait**. I can drag a region or enter percentage
coordinates with the keyboard, inspect the 160-pixel preview and apply the crop.
Only the selected reference changes. Other crops, reference details and the
original image stay intact. **Use full image** removes that reference's crop.
Cancel leaves all crops unchanged; one Undo reverses an applied crop.

Person evidence and family context
----------------------------------

In the Person workspace's **Sources** and **Notes** tabs, each reusable record
lists its precise attachment contexts. I can distinguish direct Person
evidence from evidence on a primary or alternate name, address, attribute,
association, media attachment, event participation or LDS ordinance. Family
and shared Event evidence keep their own labels. A record used in several
places has one display card with every context; its stored attachments remain
separate. Unavailable records retain their handle and ownership context.

**Create citation** and **Reuse citation** attach to the Person record. The
native reuse selector can choose an existing Citation or choose a Source for
a new Citation. **Create note** and **Use existing note** also attach directly
to the Person. To change evidence on a name, detail or participation, I edit
that particular owning item. Browsing linked records works in a read-only tree.

Citation and Note Save commit those shared records separately. Person Save
then commits their attachments. Cancelling Person changes can leave a newly
saved Citation or Note unattached; it does not undo a shared record already
saved. Editing a reused Citation or Note affects every owner. Removing an
attachment in the native Person editor detaches it without deleting the shared
record.

The **Family** tab keeps each parent and partner family separate. I can see
the main parents family, recorded relationship, family privacy, parent slots
and every child's paternal/maternal relationship, privacy and evidence.
**Edit relationship** uses the native Family child-reference editor. If a
captured relationship is changed or ambiguous, I refresh or use the full
Family editor to select it explicitly. **Add relationship** retains the native
parent, partner, child and association choices.

Relinking a media file
---------------------

In the modern Media library, I select one record in either Grid or List mode
and choose **Relink file**. I choose a replacement local file, review its path
and the affected records, then choose **Relink file** to apply the change.
I can store a path relative to my media folder without changing my preferences.

Relinking changes the shared media record's path, file type and checksum. It
keeps the record's identity, description, privacy, evidence and other metadata,
along with every owner's existing crop and reference details. I review those
crops if the replacement image has a different composition. The files remain
in their current locations. **Cancel** leaves the record unchanged; one **Undo**
reverses a successful relink.

If the tree, media, linked records or replacement file changes during review,
I reopen the review or select the replacement again before applying it.

Repository references on a Source
---------------------------------

In a Source's **Repositories** page, I can choose **Create repository and
attach** or **Use existing repository**. Both use the native Source and
Repository-reference editors. Each stored reference retains its own call
number, source media type, privacy and reference notes, including repeated
references to the same Repository. **Edit this repository reference** selects
the precise captured reference in the native Source editor; a changed list
requires me to refresh or select it explicitly in that editor.

Repository Save commits the shared Repository separately, while Source Save
persists its reference. Cancelling Source changes can leave a newly saved
Repository unattached or retain a shared edit already saved. The reference's
notes remain separate from the shared Repository's notes. An unavailable
Repository retains its reference details and native Source-editor row.
Shared Repository inspection remains available in read-only trees.

Each Repository reference also offers **Remove from source**, **Move earlier**
and **Move later**. These actions select the precise source-owned reference,
including repeated or unavailable Repository links. They remain staged until
Source Save. Detaching a reference retains the shared Repository, its contacts,
notes and other sources' references.

In the Repository inspector, **Addresses** and **Websites** retain each
contact's stored order and details. I can add an address or website, edit the
exact detail, remove it from the owner or move it earlier/later through the
native Repository editor. Addresses retain full dates, county, phone, privacy
and their own citations and notes. Websites retain the description, type,
stored address, complete address and privacy; inspection does not open a URL.
These changes stay staged in the Repository editor until Save. The Repository's
notes can also be created or reused from its inspector.

The Source and Citation **Attachments** pages also retain each Media reference's
image region, privacy, citations, notes and attributes, including the evidence
owned by each attribute. These fields belong to the particular attachment and
are separate from the shared Media record.

Media attachments in record inspectors
-------------------------------------

In Family, Event, Place, Source, Citation and DNA inspectors, I can choose
**New media** or **Use existing media** to open the owning record's native
Gallery. Each numbered attachment retains its own image region, privacy,
citations, notes and attribute evidence. **Edit attachment** selects that
specific reference, even when several references use the same Media record.
If its owning list has changed, I refresh the inspector or select the reference
in the open owner editor. An unavailable Media record retains its attachment
details and position.

Saving the owner persists the attachment. Saving shared Media changes affects
its other owners separately; cancelling the owner does not reverse a shared
Media save that has already occurred. Read-only trees retain inspection while
attachment editing is disabled.

I can remove an exact Media attachment or move it earlier/later in the owner's
recorded Gallery order, including when its shared Media record is unavailable.
The same controls are available in Person **Media**, alongside its thumbnails
and separate shared-Media editor. Removing a reference retains the shared Media
record, physical file and every other attachment. Recorded ordering can change
which image the native application uses first; it does not rewrite a crop.

Evidence on DNA records
-----------------------

The DNA test and match inspector's **Evidence** page shows citations and notes
attached directly to that record. I can create or reuse each through the native
DNA editor. **Media** retains each DNA-owned attachment and its reference
metadata. These attachments are saved with the DNA record; shared citations,
notes and Media records have separate native saves.

Attribute evidence stays beside its attribute in **Attributes**. Predictions and
common-ancestor hypotheses retain their own citations and notes in **Research**;
they remain recorded hypotheses. The **Segments** view keeps each segment's
recorded genome build and coordinates.

Maintaining DNA Match details
----------------------------

In a DNA Match's **Segments** page I choose **Add segment**, or select a
numbered segment to edit, remove or move it earlier/later. Each segment retains
its complete chromosome, genome build, both coordinates and rsIDs, cM,
weighted cM, SNP count, origin and IBD state. I keep coordinates in their
recorded build; editing this inventory does not recalculate the provider's
reported Match totals or counts. The segment list retains its selection and
viewport recovery behaviour when the inspected Match is refreshed.

In **Research** I can create and maintain predictions and ancestor hypotheses.
Predictions retain their description, probability, both MRCA-generation counts,
both sides, full/half value and their own citations and notes. Ancestor
hypotheses retain their Person reference, description, recorded confidence
and their own citations and notes. Linking a Person to a hypothesis does not
create a family relationship. An unavailable Person remains identified by its
recorded handle beside the retained hypothesis.

Unfamiliar chromosome and DNA choice values remain visible as recorded values
in their native editors. Opening an editor retains them; I explicitly select
a replacement to change them. The stored models have no segment/hypothesis
privacy fields or segment citations/notes, so Match/Test privacy and direct
evidence retain their existing ownership.

These detail changes stay staged until I save the DNA Match. Separately saved
shared Person, Citation and Note changes remain saved if I cancel the Match
edit. Exact numbered targets retain identical-looking occurrences and require
a refresh or explicit native selection when the ordered list has changed.

Researching segments across Matches
----------------------------------

In a DNA Test or Match inspector I open **Segment research**, choose the exact
kit and use **Load / reload segments**. A Test supplies its own kit. A Match
lets me explicitly choose either recorded kit. Gramps reads accessible saved
Matches involving that kit, including Matches where it is the subject or the
match. **Cancel loading** keeps the previous complete inventory. An interrupted
or failed load is reported as incomplete, without claiming that no segments
exist.

Each row retains the original Match ID and segment number, other kit and linked
person, selected kit's recorded role, chromosome, segment assembly, start/end
base pairs, cM, weighted cM and SNP count. Equal-looking repeated segments stay
separate. Selecting a row shows all original segment fields, including rsIDs,
origin and IBD state. Origin always refers to the recorded subject kit; selecting
the match kit does not reverse maternal or paternal labels.

I choose build and chromosome filters, then **Apply segment filters**. To restrict
a region, I choose one exact recorded assembly and recognised chromosome and
enter both positive base-pair coordinates in order. Invalid unfinished input
keeps the previous applied filter. Unknown or unfamiliar values remain in the
inventory; they are excluded from coordinate comparison. A segment's missing
assembly is never filled from the Test's assembly, and custom assembly names
are compared exactly as recorded.

**Use selected as reference** retains one original occurrence. After selecting
another row, **Compare selected with reference** compares recorded coordinate
ranges only when both share the selected kit, identical recorded assembly and
chromosome, and valid coordinates. It reports their coordinate intersection or
its absence. This comparison does not establish triangulation, an ancestor or
a genealogical relationship. **Open Match research** retains the existing native
family-tree comparison and recorded hypothesis controls.

I can open each original kit or its saved Person link. **Edit original segment**
opens that exact occurrence in the complete native Match editor; Save, Cancel
and Undo retain their existing behaviour. Saved DNA or person changes make the
inventory stale. Its rows and filter drafts remain available for inspection,
but I explicitly reload before navigation, editing or comparison. The same
inspection context survives a refresh of the originating record. Closing or
switching trees clears tree-local identities and pending loading.

Place names in a dated hierarchy
--------------------------------

In **Names**, I can add an alternative name, edit the primary name or edit a
specific alternative through the native Place editor. Each name keeps its
recorded language and full date. Repeated names remain separate entries.
Name Save updates the open Place editor; Place Save persists the detail.

Each alternate name also offers **Remove from place**, **Move earlier** and
**Move later**. I maintain the exact numbered occurrence, retaining repeated
names, language and the complete recorded date. The primary name retains its
separate native editing flow and is not removed or moved with the alternatives.

In **Hierarchy**, I can create an enclosing place, use an existing one or edit
a specific recorded enclosure. The native selector retains its cycle
protections. Each enclosure keeps its own parent reference and full date.
A changed name or enclosure list requires a refresh or explicit selection in
the open Place editor. An unavailable enclosing place retains its reference
and date.

Enclosures also offer exact removal and recorded-order changes, including an
enclosure whose shared Place is unavailable. I remove or move only that
reference and its recorded date; I do not delete the shared enclosing Place.
The native Place editor updates its displayed hierarchy title and keeps these
changes staged until Place Save. Changing the order can change the displayed
hierarchy, so I review the native list before saving.

Shared enclosing-place changes have a separate native save. Cancelling the
owning Place does not reverse those shared changes already saved. The linked
parent's names shown for context remain inspection of that shared Place.

When an enclosing-place link has a recorded date, the place inspector shows
parent-place names whose own recorded date periods overlap that link date.
The Names page still retains every recorded name, language and date. An
undated enclosure does not imply a historical name or hide the current record.

The Place **Websites** page offers native creation, exact editing, removal and
stored-order changes without opening a saved address. Existing **Alternative
locations** remain available with all legacy location fields and native detail
maintenance. An empty modern Place does not gain a legacy-location workflow.
Those fields remain separate from the enclosing-place hierarchy.

Family relationships from the workspace
---------------------------------------

In **Family focus**, I choose **Add relationship** to add a parent, partner or
child, or attach an existing parent family. The preview shows my focus person,
the target family, its existing parent slots and the relationship being added.
For a new partner/child family I explicitly choose my focus person's slot;
the workspace does not infer it from gender. For an existing family I retain
the recorded focus slot. Occupied parent slots are retained until I explicitly
review any replacement in the full native Family editor.

In a Family inspector I can create or select a person for an empty parent slot,
or create/select a child. The native editors retain surname suggestions,
editable Person fields, duplicate-family guidance and independent paternal
and maternal child-relationship types. Slots describe the recorded structure;
they do not determine a person's gender or a biological relationship.

Each numbered child reference has exact editing, removal and ordering controls.
Removing a reference keeps other references to that same child and their
evidence. An unavailable Person keeps its native child row, relationship types,
privacy and evidence; I can maintain the relationship without replacing the
missing shared Person.

These changes remain staged until I save the Family. The native save updates
the family and reciprocal Person links together. A Person, Citation or Note
saved in its own editor remains saved if I subsequently cancel the Family edit.
I can use **All families and relationships** to open the full Person Family page.

Preferred names and personal detail order
----------------------------------------

In **Facts**, an alternate name offers **Set as preferred name**, **Remove from
person**, **Move earlier** and **Move later**. I choose the exact numbered name,
including when two names display identically. Promotion retains other alternate
occurrences and moves the old preferred name, when populated, to the alternate
list. Each Name retains its surname components, formats, grouping, date, type,
privacy, citations and notes. The preferred name has its existing editing flow;
I change it by editing or promoting an alternate name.

Personal attributes, addresses, internet links, associations and LDS ordinances
also offer exact removal and stored-order changes beside their recorded fields.
These actions open the native Person editor and stay staged until Person Save.
Global surname grouping keeps its separate confirmation, and separately saved
shared evidence keeps its own save semantics.

Adding and maintaining Event participants
----------------------------------------

In an Event's **Participants** page I choose **Add Person participation** or
**Add Family participation**, select an existing owner and review its native
Event reference. I can change the role and participation-specific privacy,
citations, notes and attributes. The native default role remains Primary for a
Person and Family for a Family, and I can edit that role. A Family participation
remains attached to that Family; it does not expand into individual participants.

I can retain several references to the same Event with different roles and
evidence. Exact removal and ordering controls affect only the owning Person or
Family list. The shared Event retains its date, type, place, description and
separate direct evidence.

I save the Person or Family to persist the participation. A shared Event change
saved in the Event reference editor remains saved if I cancel the owner edit.
If the Event, owner or ordered reference list changes while I am choosing an
action, I refresh or continue explicitly in the native owner editor.

The Family **Events** page offers **New family event** and **Use existing
event** through its native Family event-reference editor. Person timeline
menus offer exact participation removal and movement on the actual Person or
Family owner. An unavailable Event retains its native participation row, role,
privacy, citations, notes and attributes; I can detach or reorder it while
retaining those other records. Recorded ordering does not alter the timeline's
chronological sorting. Person Save retains its native birth/death selection
updates after participation changes.

Family LDS ordinances
---------------------

The Family **LDS** page retains every ordinance's type, date, status, temple
name and raw code, Place/Family links, privacy, citations and notes. I can add
an ordinance through its native family-ordinance editor, edit an exact saved
ordinance, stage its removal or change its stored order in the Family editor.
The Family's Save persists those details. Shared Place, Citation and Note
changes have separate saves.

Saved ordinances remain visible when the hide-LDS preference is enabled.
With no ordinances, the page follows that preference. An unrecognised saved
temple code remains visible and selected in the native editor until I choose
a replacement; it is not silently converted to an empty value.

Direct evidence in record inspectors
-----------------------------------

The Family, Event, Place, Media and DNA **Evidence** sections let me create or
reuse citations and notes through the owning record's native editor. Source,
Citation and Repository inspectors offer the same native note choices. Shared
records remain reusable; they are not copied when I select an existing one.
The owner's Save persists each attachment. A new or edited shared citation or
note is saved separately and can remain after I cancel the owner's changes.

Each direct attachment has its own numbered card. I can edit the shared record,
remove just that attachment, or move that recorded occurrence earlier or later.
The same choices appear for Person citations in **Sources** and Person notes in
**Notes**. If a handle occurs more than once, removing the later occurrence
retains the earlier one and its recorded position. Native sorted citation and
note lists use the selected stored occurrence rather than the first matching
handle. Unavailable shared records can still be detached or reordered.

Removal and ordering stay staged until I save the owner. Removing an attachment
does not delete its shared citation or note, or evidence attached to a name,
participation, media reference, attribute or another detail. The contextual
evidence cards below the Person's direct attachments still show all those owners.

Evidence on child relationships, event participations, attributes, names,
media references and DNA hypotheses stays with those particular details.
The Event's direct evidence belongs to the shared Event, rather than to any
one participation. Read-only trees retain evidence browsing.

Shared Media metadata and evidence
----------------------------------

The Media inspector's **Details** page shows its ID, description, full recorded
date, MIME type, exact stored path or URL, recorded checksum and privacy.
Displaying a checksum does not verify the current file. Inspection does not
open its path or contact a URL. Changes to this shared Media record affect
every owner; individual crop, reference privacy and attachment evidence stay
on each owner's Media reference.

In **Evidence**, I can create or reuse direct citations and notes, read formatted
note content and inspect tags. In **Attributes**, I can add or edit an exact
attribute with its own value, privacy, citations and notes. Repeated attributes
remain separate. Attribute Save updates the open Media editor; Media Save
persists it. Shared citation and note saves remain separate.

I can save metadata and evidence on an existing Media record whose file is
missing while retaining its unchanged path, recorded MIME type and checksum.
This does not relink, copy or repair the file. A new or changed invalid path
still requires correction before Save.

Attributes on native records
---------------------------

The Family, Event, Source, Citation, Media and DNA **Attributes** pages retain
each stored attribute separately and offer **Add attribute** and **Edit this
attribute**, **Remove from record**, **Move earlier**, **Move later** and
**Manage attributes**. Exact maintenance selects the captured object in the native owner
editor. A changed attribute list requires a refresh or explicit selection in
that editor; equal-looking attributes are not interchangeable.

Family, Event, Media and DNA attributes keep their own privacy, citations and
notes. DNA markers retain their native custom attribute types. Source and
Citation attributes contain type, value and privacy only. Repositories have
no attribute field. Attribute Save updates its owner's staged data, and the
owning record's Save persists it. The secondary editor's **Cancel** restores
the detail retained by that owner. Shared citation and note saves remain
separate from cancelling detail edits.

Removing or reordering an attribute stays staged in its owner editor until I
save the record. Removal retains shared citations and notes. Recorded order
remains separate from any temporary sorting in the native attribute table.

Tags on native records
----------------------

Person **Facts** and native record inspectors show every recorded tag assignment,
including unavailable tags and historical repeated assignments. I choose
**Assign or remove tags** to open the owner editor's native tag selector. Checked
memberships stay in their original recorded order; new assignments are appended
in the selector's native order. A repeated membership is labelled with its
recorded count and stays repeated until I explicitly uncheck that tag. Unchecking
it removes its membership assignments from this owner.

Tag membership stays staged until I save the owner. **Cancel** retains the prior
list, including unavailable tags. If the tree, owner editor, recorded membership
or a newly selected tag changes while the selector is open, I select again; the
application does not silently replace or discard saved assignments.

**Manage tags and priority** opens native shared tag management. Tag name, colour
and priority changes have separate saves and affect all records using those
tags. Shared priority is distinct from an owner's recorded assignment order;
cancelling that owner does not undo shared tag changes. Read-only trees retain
tag inspection while assignment and shared management are unavailable.

Browsing historical place paths
-------------------------------

In a Place's **Hierarchy** page, **Browse historical hierarchy** offers
**All recorded periods**, an **Event date** when I arrived from an event, or
**Choose date** with the native date entry and date editor. **Apply viewing
date** updates the browser. An empty or invalid custom date retains the
previous result and asks me to correct the entry.

All recorded periods keeps the dates on each enclosure without implying that
every alternative path existed at once. A chosen context uses native place-date
matching at every level, using the entered date's start anchor. Partial dates
and periods retain their entered precision; the browser does not claim to have
evaluated every day in a period. Undated names and enclosures remain visible.
Dates whose applicability cannot be determined remain labelled as indeterminate.

Each matching enclosure remains a separate branch in recorded order, including
repeated occurrences and overlapping alternatives. Names keep their own
language and date. Cycles stop with a labelled row, unavailable or filtered
parents stay visible, and a place with no applicable enclosure is distinguished
from one with no recorded enclosure. Selecting an available row offers its
native Place link. **Load more historical paths** continues larger hierarchies;
failed reads retain the readable paths and explicitly report incomplete results.

The date entry draft, applied context, selected occurrence and expanded paths
stay with my pinned Place task and survive a refresh of that same record.
Path identity includes each recorded enclosure occurrence, so changed or moved
references do not silently select a different place. Closing the tree clears
that session state. Historical browsing works in read-only trees and changes
no saved names, dates, enclosures or coordinates. Existing enclosure creation,
editing, removal and ordering remain available below the browser.

Historical names on the Places map
----------------------------------

In the modern **Places map**, I can enable **Use viewing date**, enter a native
date and choose **Apply viewing date**. The displayed place names use the native
place format and language, including date-applicable names and the first
applicable enclosure path. Partial and ranged dates use the native start anchor;
the Place inspector's **Hierarchy** browser shows other recorded paths.

Apply changes names on the current map and its hover/missing-coordinate lists.
It keeps the displayed places, marker counts, coordinates, map position, zoom,
loaded GPS and tracks. It does not rerun my filter or request another map
provider. Places without usable coordinates remain identified in the native
list. Disabling the viewing date and applying restores native default naming.

Pinned map tasks retain their displayed Place handles, applied date, pending
date text and viewport. Returning to a pinned task reads its surviving places
again, so current data remains authoritative. Closing or changing trees clears
map-local dates and handles. These controls never save historical names,
coordinates, enclosure relationships or global display preferences.

The other native geography views provide the same viewing-date controls for
event, person, family, comparison and descendant-movement map labels. Apply
updates the existing marker, hover and missing-coordinate names, including the
native comparison lists. It retains every non-name field, event date, marker
count, distance result and route. The selected date changes the display context;
it does not change the recorded event dates or coordinates.

Each pinned task retains its applied date, pending input and map viewport beside
the native record-history scope. If the descendant map is still generating,
returning to a task keeps the previous naming until generation finishes, then
applies the saved date to the complete displayed result. Replacing that
generation, changing trees or closing the view retires its pending callbacks.
If generation fails, the previous date and editable draft are retained with
visible guidance to reopen the map.

Historical names in the native Place tree
----------------------------------------

The native Place tree offers **Use viewing date**, the native date entry and
**Apply viewing date**. This date controls the displayed Name and formatted
Title using the existing language and place-display settings. The tree keeps
its stored enclosing-place structure; I use the inspector's historical
Hierarchy browser to review every applicable alternative path.

Applying a viewing date keeps surviving selections and expanded branches.
Pinned list tasks retain both the applied date and unfinished date text beside
their own query and selection state. Unchecking **Use viewing date** and
applying returns to native default names and settings. Switching trees clears
the viewing date. These controls do not change recorded enclosure order, drag
payloads, coordinates or saved place names.

Keeping a merge review current
-----------------------------

After **Find Possible Duplicate People** completes, I select a candidate pair
to compare its current saved names and public Gramps IDs, recorded birth and
death dates and places, main parents, partners and family memberships. **Show
more family context** continues long family lists. The same panels stack on a
narrow window. **Open person** opens the exact person in the original tree.

The table shows a **Search rating**, a native weighted matching score, alongside
the completed search's threshold and Soundex choice. It is not a probability.
Table names belong to that completed search; the selected identity summaries
show current saved records. A saved change to people, families, events or places
makes those scores stale and disables **Open merge review**.

**Rerun this search** uses the captured settings and the native cancellable
search. The previous complete result remains available if the replacement is
cancelled or fails. A complete replacement, including zero candidates, replaces
the list. Reusing the review window keeps any already-open native merge choices.
I finish or close an existing merge review before opening another selected pair.
After a merge, I rerun the search to calculate current ratings. Closing or
switching trees clears the original identities and requires a new search.

In both Classic and Modern merge dialogs, my field choices refer to the saved
records shown when the comparison opens. A save elsewhere can change those
records or their linked relationships. The comparison then remains visible,
but **Merge records** is unavailable until I choose **Reopen fresh merge review**.
That action reloads both records, their native field choices, proposed result
and reference inventory. It resets the previous field choices so I can review
the current data explicitly.

The same protection applies to all eleven native merge record types. Switching
or closing the original tree requires a new merge selection; read-only trees
cannot apply a merge. An unavailable record stays reported rather than being
substituted by another record. A failed merge retains guidance to reopen the
saved records and review their current state before another attempt.

The existing native merge transactions, Person/Family reconciliation and Undo
remain in use. Reopening a review does not run a merge or accept any decisions.

Research questions and their record contexts
-------------------------------------------

On the **Research desk**, **New research question** creates a standalone native
To Do Note. **New question for a record** lets me choose the record type and
the exact owner before writing the question. The owner opens on its Notes page;
I finish the Note editor and save the owner to keep the attachment. A separately
saved Note remains in the tree if I cancel the owner.

Each question offers **Attach question to a record** to reuse that same shared
Note on another selected owner. This opens the native owner's Notes page and
stages the attachment for owner Save. It does not copy the question or remove
any existing ownership. **Linked record contexts** loads up to eight owners on
expansion and distinguishes direct Note attachments from references inside
their details. Its record links return to the original tree's native views;
the Note's **Used by** page remains available for the full ownership list.

**Load more questions** continues the current Note scan in batches of eight
questions without replacing the rows already shown. Read failures retain
readable rows and selectable diagnostics; **Retry questions** restarts only
question discovery. Switching trees resets pagination and removes old contexts.
Read-only trees retain question and ownership inspection. Creation and
attachment choices require a writable tree; a changed question, owner or tree
must be refreshed before those choices can apply.

Research assistant and research briefs
--------------------------------------

On the **Research desk**, the **Research assistant** can build a local
research plan for the person I am working on. Building a plan only reads
this tree. It checks recorded births, deaths, parents, events, citations,
media and possible duplicates, shows how many counted claims carry a
citation, and lists each suggested investigation with the recorded reason,
records worth trying and the evidence that would resolve it. Suggestions
are leads to investigate in original records, not conclusions about who a
person was or who they were related to.

**Open related record** returns to the underlying native record.
**Copy search** copies an example catalogue search for me to run in any
archive or catalogue; the program does not search or send anything.
**Create research question** opens the native To Do Note editor prefilled
with the suggestion; nothing is saved until I save that Note.
**Preview research brief** shows a plain-text brief I can copy myself into
a catalogue, message or AI tool, or save as a Research Note for review.
The shareable/AI-ready brief withholds a living or private person's
details unless I have explicitly enabled them in
**Preferences → Research assistance**. The program never sends a brief
anywhere. Indexes, hints, other people's trees and AI answers remain
leads: I inspect original records, keep exact citations and record
searches that found nothing in the brief's search log.

On wide windows the desk places the assistant and research questions
beside saved searches and the hint queue; I can drag the divider. Turning
the assistant off in Preferences hides only that panel.

The **Person** workspace shows the same recorded-claim coverage and my
next research lead under the person's identity, with **Research plan…**
opening the full assistant for that person. On the Research desk,
**People who most need evidence** scans this tree only when I ask and
lists the people with the lowest share of recorded claims carrying a
citation, so I can work through them in order. **Record a search…**
stages a structured search-log entry — repository, date, names and
places tried, date range and result, including not found — as a Research
Note for me to review and save, so later work does not repeat the same
search blindly.

From a media record's **Evidence** page, **Transcribe this media** opens
a Transcript Note with transcription conventions — copy wording and line
breaks as written, mark uncertain readings as [word?] and unreadable
text as [illegible], and put anything I add in [square brackets] — staged
on the media record. I finish the Note editor, then save the media record
to keep the attachment; the transcription then appears with the media's
other notes and in the evidence reader. A transcription is my reading of
the record, not a replacement for inspecting the original. In the brief
preview, **Save brief to a file…** writes the exact displayed brief to a
file I choose. The **Research Brief Report** in Reports produces the same
brief in the report formats I choose, privacy-checked unless I change
its options. Local briefs also list my recorded family, associates and
neighbours (FAN) — parents, siblings, partners, children and recorded
event participants — as leads for cluster research; they never appear in
shareable briefs.

Add-on drafts in research tasks
-------------------------------

When an add-on supports research-task drafts, I can keep different unfinished
control values in pinned tasks. Switching tasks restores those values in the
same live add-on instance. It does not run a tool, apply a record edit or save
preferences. Tool-window drafts remain attached to their originating task.

These drafts exist only in memory. Closing a task or family tree removes its
drafts; removing or replacing an add-on instance removes that instance's
drafts. A detached Research Widget keeps its draft while it still belongs to the same
view. Existing add-ons retain their normal behaviour; specialised draft
restoration requires explicit support from the add-on.

Scope in Reports & tools
------------------------

The native catalogue identifies the current family-tree scope before opening a
report or tool. Reports show that their output depends on the report's options
and filters. I can see reviewed impact summaries for built-in index rebuilds,
database repair, unused-object removal, citation merging, Gramps ID reordering
and event sorting. Other tools show when their exact impact remains undeclared;
the catalogue does not execute a tool to guess its effects. Existing tool
configuration and launch paths remain native.

Configuring a running add-on
---------------------------

In **Add-ons**, I select a registered View or Research Widget to see its **Running
instances**. Each row identifies the owning view, pane and instance title;
detached instances keep their original pane identified. If several instances
match, I select the exact row before choosing **Configure selected instance**.
For a View, I choose **Configure selected view**.

Gramps opens the owning native view and its existing settings window, selecting
the chosen Research Widget's configuration section. The original options, per-instance
Save button, layout, title, height and expansion controls retain their native
saving behaviour. This action does not add an instance or change its docking,
placement or count. An already-open settings window keeps its unfinished input.

If I added the instance after that settings window opened, its section may not
yet be present. I keep any unfinished input, close the settings window when
ready, then reopen configuration to include the current instances. Some
Research Widgets have no configurable options. If no running instance is listed, I
open or add it through its normal native view or Research Widget menu and refresh the
catalogue. Browsing the list does not load extensions or build their controls.

Composing a book
----------------

In the modern desktop's book window, I search available reports by name,
category, description or report ID. **Add section** adds the selected report
to my book. Searching does not load reports, change my current sections or
save anything.

My sections are numbered in their output order. I select a section and use
**Move up**, **Move down**, **Remove section** or **Section options**. I can
include the same report more than once, with different options for each
section. The catalogue and sections appear beside each other on wide windows
and stack on narrower windows.

**Save book**, **Open book** and **Manage saved books** retain their existing
native workflows and confirmations. **Clear book** clears the current
composition. **Generate book** opens the full native output options, including
document format, paper, margins, destination and viewer settings.

In **Generate Book**, I choose **Generate preview** to read the complete ordered
book before saving a document. Its supported native reports share one page
sequence, including the **Table Of Contents** and **Alphabetical Index**. Repeated
sections retain their own options and selected styles. I use the same previous
and next page buttons, Fit page, Fit width and zoom controls as report previews.
Paper dimensions, margins and the selected PDF or PostScript format apply to
the whole book.

Previewing does not save the book, change section options or report defaults,
write to the destination or open an external viewer. Changing output controls
or tree data discards the old pages. If any section or format needs its own
adapter, Gramps names the unsupported sections and keeps normal book generation
available. Books exceeding 32 sections or the interactive output limit are
refused as a whole; the preview does not omit sections or produce a partial book.

Reading evidence beside an original
----------------------------------

I open **Read evidence** in the Evidence workspace or a source/citation inspector.
The evidence-context selector chooses the source or a particular citation.
Original attachments identify their owning source or citation and reference
number. Two references to one media record remain separate choices, including
their independent crops. Source attachments retain their source label when
shown beside a citation.

I select a note independently of the image. Its recorded type, ID and owner stay
visible, and its formatting is preserved. Displaying them together does not
create a relationship between the image and that note. The full native records,
editors and existing evidence tabs remain available.

The preview shows the full original. **Saved reference crop — thumbnail** shows
that attachment's crop without changing the file. **Fit**, **Actual size** and
zoom only change the display. Missing files retain their stored paths; available
non-image files use **Open original file**. External links are not downloaded
for preview.

The panes appear beside each other on wide readers and stack on narrow readers.
**Sources** collapses the catalogue without losing my search or selection. While
I read evidence, the research inspector opens from its header control without
occupying a permanent third pane or changing my saved inspector preference.

Import failure and recovery
---------------------------

Before I import a local file into the current tree or a new tree, Gramps shows
the selected file, format, destination and any available read-only assessment.
For current Gramps XML files, the assessment counts primary record elements
after a complete scan of plain or gzip input. It does not predict which records
will be created or matched during import. Unsupported content, duplicate
candidates, media availability and privacy remain explicitly not assessed.
For GEDCOM files, the assessment counts recognized top-level record types after
a complete structural scan. Unknown top-level records are flagged; nested
extensions and field-level support remain unassessed. Gramps reports repeated
top-level cross-reference IDs within the input file; it does not compare names
or records with the destination tree. Media availability and privacy remain
unassessed.
Other importers remain available and show ``Not assessed`` unless they provide
their own analyzer. Pro-Gen explains that its companion files and import
choices are required before assessment. Legacy GRDB import displays conversion
guidance and does not import records. Cancel leaves the destination unchanged,
and Gramps checks that the source file has not changed before importing it.

When I import into the current tree, the undo-history warning applies even if
the tree contains no people. A missing input is rejected without creating a
file at that path. If an importer reports failure or stops with an exception,
Gramps shows the failure and restores the controls. I inspect the tree for
partial changes before importing again; a failed batch import is not a
guarantee that nothing changed.

Inspecting retained import results
---------------------------------

After an import, I inspect **Import results** for the exact destination, the
importer's original report and its notices. A normal return without a report is
identified separately from a reported failure or exception. The notices remain
selectable plain text; existing native warning, error and recovery dialogs still
appear. CSV notices identify physical source lines, ignored rows, missing cells
and the native fallback decisions. Its report labels parser-declared counts.

**Saved totals** shows Before, After and Net change for each native category,
including DNA tests and matches. These differences describe net saved counts;
they do not identify which records were imported, created or updated. Zero net
change can include edits, and an unavailable count is not zero. I select a
category and choose **Inspect selected record list** to inspect the current
destination, without treating that whole list as an import inventory.

I can reopen current-tree results from **Help → Import results**, choose an
earlier retained attempt and use **Copy result** explicitly. Private paths and
diagnostics stay in memory until the tree closes or is replaced; they are not
added to Local activity or sent elsewhere. Closing a result does not undo an
import. After a problem I inspect for partial changes before importing again.

For imports into a separate tree, **Import results** in the Family Tree manager
retains the report and snapshots without opening that tree. **Select destination
tree** selects its exact catalogue entry. I still choose **Open selected tree**
separately, using the normal native tree-transition controls. The current tree
remains open during the import; reports disappear when the manager closes.

Restoring an exact generated copy
--------------------------------

After Quick Backup or a native XML/package export, I can choose **Restore this
copy into a new tree**. The GEDCOM export offers its declared ``restore.gpkg``
companion for native recovery. Other exporters retain their own contracts;
Gramps does not infer recoverability from a filename extension.

The Gramps AI Desktop MCP can inspect and operate an explicitly connected
Gramps session through its installed desktop add-on. That control surface is
separate from GEDCOM export/import: MCP availability does not enable automatic
GEDCOM synchronization, and the desktop program does not require the MCP add-on
for its ordinary local workflows.

**Family Trees → Saved copies and recovery** lets me reopen the current session's
generated copies, read their exact recovery path and media limits, and explicitly
copy recovery details. These receipts stay in memory until the source tree closes
or is replaced; the files themselves are retained. A receipt requires the same
local file identity. If that file changed, I choose it through the normal
**Restore backup** route to review its current contents.

The recovery action releases export mode and opens the native Family Tree manager.
I review the exact file and registered native importer before import. The existing
configured backend and login choices apply, and the result desk retains notices,
native statistics and net saved totals. My current tree remains open. I select
and open the new destination explicitly, then inspect it; a writer's successful
return is not proof of full recovery or preservation of records excluded by filters.

XML copies retain external media links rather than media file contents. Packages
include readable media; missing files remain a limitation. The package importer
keeps its existing extraction-directory protection. If a previous restoration
already created a ``.media`` directory, Gramps reports that conflict rather than
deleting it or silently overwriting its contents.

Cancellable unused-object discovery
----------------------------------

In **Remove unused objects**, I choose any of the existing seven categories and
use **Find**. The progress dialog offers **Cancel** between native backend reads.
One blocking database query must return before cancellation can take effect.
Discovery never deletes records and does not publish an incomplete result.

My previous complete review and its marks remain in place while a replacement
search runs. Cancellation or failure retains them. A complete replacement keeps
the sort choice and surviving selection, and starts its new rows unmarked. I
mark only the objects I intend to remove. The existing native summaries, editors,
category preferences and atomic deletion/Undo workflow remain available.

Saved-record changes during discovery stop publication of a mixed-state result.
Older rows remain inspectable, but I run **Find** again before deletion if saved
records changed. Tree close or replacement clears the old identities and retires
pending discovery. To Do and Link notes remain protected using their native note
types in every interface language. Cancellation applies to discovery; it does
not interrupt the deletion transaction.
