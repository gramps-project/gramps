[Gramps](https://gramps-project.org/)
=======================================================

I use Gramps for genealogy research on the native GTK desktop.
Research Widgets provide the dashboard and record-side tools previously called
Gramplets. This is a locally maintained edition of Gramps; original
author credits, copyright and third-party licences remain in [AUTHORS](AUTHORS)
and [COPYING](COPYING).

The `gramps` command, Python package, profile locations, plug-in identifiers and
Gramps XML/GEDCOM interchange remain compatible. The links and badges below refer
to the upstream Gramps project.

[![GitHub CI](https://github.com/gramps-project/gramps/actions/workflows/gramps-ci.yml/badge.svg?event=push&branch=maintenance/gramps60)](https://github.com/gramps-project/gramps/actions/workflows/gramps-ci.yml?query=branch%3Amaintenance/gramps60)
[![codecov.io](https://codecov.io/github/gramps-project/gramps/coverage.svg?branch=maintenance/gramps60)](https://app.codecov.io/gh/gramps-project/gramps/branch/maintenance/gramps60)
[![Translation status](https://hosted.weblate.org/widgets/gramps-project/-/gramps/svg-badge.svg)](https://hosted.weblate.org/engage/gramps-project)

Gramps retains the genealogy workflows, settings and add-on
interfaces of its Gramps base.

**Desktop edition 7.0.0** is a release of this fork, not a new upstream
Gramps API. The existing `gramps61` profile, base 6.1 add-on catalogue and
database schema 23 are retained. Back up your trees and media before an
upgrade. Use a separate installation for a fresh profile.

**Updating on Windows:** run `Gramps-Setup.exe` and compare **New build**
with **Installed build**. If Gramps is still open, save your work and close
it. Select **Check again**, confirm the existing folder, then **Upgrade**.
The check does not install anything or force Gramps to close. **Install a
separate program** starts with an empty profile in a different folder.

**Start in the research desk.** Select a family tree, resume the current
person or open a live record total. Use the layout switcher to keep the
desk, your Research Widgets or both on screen. Star a view in the sidebar
to pin its name without storing a person's details. **New** uses the
original record editors. **Tree files** groups import, export and recovery.

**Find a view or tool.** Choose **Research** in the sidebar selector. Use
**Find** to search by view, category or tool name, or use the list button
to browse all destinations. This searches installed views, including add-ons,
and sidebar actions, not your records. Press **Down** or **Enter** to focus
the first available result, then **Enter** to open it. **Escape** returns to
your shortcuts. Changing trees clears the search. Other sidebar layouts and
your existing pins remain available.

**Switch views anywhere.** In the modern workspace, select the current view
title on a wide window or press **Ctrl+Shift+K** if unassigned. Search installed
views, including add-ons and chart layouts, even with the sidebar hidden.
Select a result or press **Enter** to open the first available one. Press
**Escape** to dismiss the list. This does not replace your saved sidebar.

**Switch charts from the sidebar.** Open the arrow beside **Family tree**
to choose the direction of the ancestors, the ancestor fan or the relationship
list. These options use the same chart, not a copy of your tree. In **Find**
you can type **Family focus**, **Family tree**, **horizontal left** or
**vertical above**. To see mapped places, use **Tree Mapper** when installed.
Use **Jump to** at the foot of the chart to focus a generation or follow
the highlighted family path without opening a different record.
Choose **Overview** to see the whole branch. Click near a person to focus
their card, or use the arrow keys in the overview to pan. **Page Up** and
**Page Down** on a card follow generations. Search includes off-screen
relatives and every page of the relationship list.

The person overview puts a timeline beside close family where space permits.
Type a name or ID in **Family tree** and press Enter to inspect a match
without changing the starting person. **Evidence** pairs a filterable
source catalogue with a reader. **Media → File actions** contains relinking,
copying and portrait cropping. A missing optional image metadata reader
no longer interrupts startup. See the [desktop guide](docs/family-tree-workspace.md).

**Integrations → Services** filters locally by task or website. A directory
entry is not a signed-in account, a provider approval or a live hint feed.
Check the displayed capabilities and review any fields before sending them.

For a downloaded GEDCOM, select a person, open **Record search**, choose
the local GEDCOM option and leave the name blank. **Across the file** can
find a shared birth or death year and a matching parent, partner or child
even beyond the first 50 results. With date and relative screening enabled
in **Standard** or **Strong matches first**, **Different name · year + relative**
opens a separate list of leads. Both clues must be on the same record.
Nothing is uploaded, imported or merged. See the
[file comparison guide](docs/family-tree-workspace.md#find-leads-across-a-whole-file).

The shared GTK header shows the active view when space permits. Narrower
windows keep tree selection, search and the inspector available with labelled
controls. **Preferences → Appearance** offers two high-contrast palettes,
text scaling, compact spacing and reduced style transitions. The classic
workspace remains available.

In **Family tree**, choose **Compare tree…** to check a local GEDCOM against
the people on the chart. On smaller screens open the menu beside **Choose…**.
Use the arrows to visit exact name matches, then **Review GEDCOM matches**
in **Records**. The highlighted path starts at the chart root. The card's
relationship is relative to the Home Person when one is set. A name match
is neither proof of identity nor a provider's Smart Match. Nothing is uploaded.
Choose **Name + year** to narrow the chart to namesakes with a shared birth
or death year. In **Records**, choose **Compare names with a shared year**
to see those candidates or **Review GEDCOM matches** to compare all namesakes.
With **Compare relatives in Standard modes** enabled in **Standard** or
**Strong matches first**, **Compare names with a shared relative** searches
all eligible namesakes in the file, not just the first page. The button
appears when a parent, partner or child name also matches in the same role.
For example, a parent's name will not count as a matching child. Other
dates, places and relationships may still conflict.

**Review GEDCOM matches** also offers the **Across the file** groups without
choosing the file again. For a card with no matching name, look in **Records**
for **Check other names by year and relative**. This checks the local index;
it does not open a differently named record until you choose that group.
The chart count still includes only people with an exact name match.

For other searches, select a card and choose **Records**. The comparison is
for that person, not necessarily the Home Person or the centre of the chart.
Use **Expand person details** for more room, then **Show family tree** to
return without losing the comparison. Switching cards or leaving the Records
tab discards the search. The **Deferred record review** badge marks a local
decision, not a new provider hint. Repeat the search to revisit that version
of the listing. Search terms and result pages are not saved in the journal.

In **Open Archives · name search**, choose **Load archives** or **Load source
types** to browse the provider's public lists. These requests send no name,
tree details or account key. Narrow a list locally, choose a value and review
the search fields before giving permission. Changing the selection or sort
order requires fresh permission. If a selection is missing, choose a value
before searching. Only choose **Any archive** or **Any source type** when
you want to remove that restriction. Clear the search to discard both lists.

Use **Filter this page locally**, **Previous result** and **Next result** to
review a page without another request. Filtering clears selected comparisons
and their approvals. Record numbers still refer to the original displayed
page. **Next page** is a separate action and can contact the provider.

In **Find a command**, type a command, menu section or shortcut. The count
distinguishes matches from available actions. Press **Down** to browse, **Up**
from the first available result to return to search, or **Enter** in the search
field to run the first enabled match. Long labels wrap and shortcut hints move
below commands when the window is narrow or text is large.

In **Help → Plugin Manager → Review archive**, choose a local `.zip`, `.tgz`
or `.tar.gz` add-on. The inventory shows registration files, expanded size
and a SHA-256 digest. Copy the digest to compare it with a trusted publisher's
value. The review neither installs nor runs the add-on. A matching digest
does not prove the code is safe. Use **Addon Manager** separately to install
only add-ons you trust. Installation can run Python registration code.

Please read [**COPYING**](COPYING) first.

Please read [**INSTALL**](INSTALL) if you intend to build from source.

Tree safety in the native desktop
=================================
In **Family Trees**, select a SQLite tree. In the modern workspace, choose
**Check storage** to check the database file without opening a tree for editing.
The check runs locally and can be cancelled. **Open read-only** opens a closed
tree for review, without upgrading it or setting it to reopen on startup.
Neither operation establishes that a backup can be restored.

To upgrade a Berkeley DB tree, close all writers and keep an independent
backup. The Windows Setup build includes the legacy reader. On other systems,
install the optional binding first. Gramps checks its pre-upgrade ZIP,
converts in a private directory and retains the original files. The destination
filesystem must support hard links. If a lock or an existing SQLite file stops
conversion, do not delete it to force a retry. Check the tree and its backups.

With GNU RCS and its `diff` dependency installed, **Archive** records a tree
revision and **Extract** imports the selected revision into a separate tree.
An archive does not replace a backup of the media files. If extraction fails,
keep the original archive and check the error before using the new tree.

**Remove Family Tree** permanently removes the selected folder, including
files stored inside it. Back up first and close other copies of Gramps. The
manager checks the tree identity again after confirmation. If a file is
locked or the folder contains a link or junction, stop and inspect the folder.
An interrupted removal can leave some files missing. **Retry removal** is a
new decision, not an undo operation. Removing one archive version checks the
selected archive separately and does not remove the tree.

The command line matches removal patterns against the **whole tree name**.
Read each prompt: pressing Enter takes the bracketed choice. The interactive
removal and overwrite prompts default to no. Automated acceptance bypasses
interactive confirmation; do not use it to explore patterns.

Drag records between windows in the same Gramps session. Plain text and local
file drops use separate formats. Drag a local file into a gallery to link it;
use a supported import format to transfer records between separate sessions.

If Gramps cannot read the complete report or tool settings file, it leaves the
file in place rather than replacing it with defaults. If another window saved
changes first, reopen the report or tool to read those choices before editing.
The verification tool also protects unreadable or externally changed marks.

If another application is briefly reading the recent tree list on Windows,
Gramps waits up to 100 ms before giving up on the update. It does not retry
an access denial. A missed recent entry does not delete the tree: open it
from **Family Trees**. When importing old preferences, a stored `False` or
`0` stays off, including for FamilySearch writes and add-on installation.

When preparing a report, type a destination or use **Choose report file**.
The chooser starts from the edited path. If a folder no longer exists, it
tries the nearest existing parent. Cancelling leaves the original entry
alone. Choosing a name does not generate a report or approve overwriting
an existing document. Review the destination and privacy options before
generating the report.

### Research without changing a tree

Open **Research Desk → Evidence coverage** to find people with uncited
claims. **Scan evidence coverage** checks the first 2,000 people by default.
Tick **Scan the entire tree** before starting to include later records. You
can cancel without changing the tree. The worklist shows up to eight people
with the lowest share of cited claims. It reports unavailable records and
whether the scan stopped at the local limit. A citation count does not
establish that the evidence is correct.

**Save summary** includes the tree name and the people shown. Treat this
as a private document. For a brief about one person, choose **Plan**, then
review the brief mode and the text before saving or copying. Save outside
the open tree folder. Use a new file or choose a writable `.txt` document
that is not a link. If the tree or privacy settings change, scan or build
the plan again and review the new text. Neither action uploads a file.

Open **Connections → Services** and choose a task. For example, select
**Compare a local GEDCOM** to find file comparison routes, or **Search
without a key or token** to find online searches that do not request a key in
Gramps. Narrow the list with words from a name or website, in any order.
**Clear filters** restores the full list and returns focus to the search box.
Filtering works offline. A listing does not imply that you have an account,
a subscription or an API grant. **Unconfirmed services** lists sites without
a confirmed file or search route.

Choose **Review hints or find matches** for two distinct workflows:
**FamilySearch** opens the native account or linked-profile review. With a
linked person selected, choose **Check FamilySearch record hints** for the
original record and Source Linker, or **Find possible duplicates** for a
read-only comparison of tree profiles. These require separate application
permissions and sign-in. Neither action merges people. **Open Archives**
opens a blank match search for a name and birth year. The same search is on
**Connections → Hints**. Choosing a route does not start a search or sign you in.

**Sending changes to FamilySearch** is separate from checking hints. It
requires a connected account, a writable tree, permission from the service
and website writes enabled in Gramps. Review the saved person's privacy and
link before opening the FamilySearch tools. A public record can still contain
sensitive information. Only send material you have permission to share.

- **Export to FamilySearch** lets you include parents, partners and children
  separately. A group you turn off stays out of the export even after
  **Select all missing**. An existing link with an unknown status is not
  permission to create a second person. New profiles use the primary name,
  gender and available public birth and death facts. Baptism and burial are
  not substitutes. Unknown parentage does not assert a biological link.
- **Sync to FamilySearch** compares a linked person. Each row starts on
  **Keep FamilySearch**. Check the dates, values and file paths, enter a
  change message and choose **Apply selected**. Alternate names stay
  alternate. Only unchanged local files up to 64 MiB are eligible as
  memories. A note title alone cannot authorise replacing another note.
  Start again if the tree, account or confirmed record revision changes.
- If an upload stops, check FamilySearch before trying again. Earlier changes
  may have reached the service. Confirmed local links are saved separately;
  undoing a local link does not undo a change on the website.
**Find a profile by ID** lists WikiTree and Geni. The cards under **Accounts**
also lead to the relevant searches and **View service options**. Manual file
exchange does not give Gramps access to Ancestry hints or MyHeritage Smart Matches.

**Compare records** pairs each name, date and place with the matching field
in your tree. On narrow windows the two values stack. Choose **Show only
differences and missing values** to hide identical wording without accepting
or rejecting a result. Clear or cancel the lookup to discard it. Similar text
does not prove identity, and different date formats may describe the same day.

The file buttons open local assistants; they do not send files. Back up the
original tree and review downloads in an empty tree before combining records.
An import into the open tree clears undo history. Check the destination in
**Review import**. If the file or tree changes before the importer starts,
Gramps stops. Reopen the intended tree for editing and review the file again.
When restoring a backup, a separate tree may already have been created.
Check **Import results** before using that tree or retrying. Cancelling the
chooser does not clear the open tree's undo controls.

Check privacy filters before exporting. Do not upload a Gramps recovery
package as part of an ordinary GEDCOM transfer. Service copies use a separate
set of filters for private records, people assessed as living and unlinked
records. They omit the researcher's header details. Use a new filename and
inspect the result: notes and citations may still mention living people.
The ordinary **Export** command remains available for backups and custom scope.

In **Final confirmation**, check the name and folder. If the file already
exists, applying an ordinary export may replace it. If the tree, selection or
destination changes before writing starts, Gramps stops. Choose **Review
export again**, then **Back** to change the options or destination. If you
switched trees, close the assistant and start from the intended tree. If a
writer reported an error, check for partial output before retrying.

For a native XML or package backup, use an **unfiltered** export to preserve
DNA tests and matches. A filtered export stops if the tree contains DNA or
Gramps cannot check it. Ordinary XML keeps the selected media paths; it does
not copy the files. When replacing a file through **Export**, Gramps finishes
writing the new copy before rotating the previous file to `.bak`. Protect that
backup too: it can contain data excluded from the new export.

Filtered native exports keep bookmarks only for records actually written and
surname groupings only for surnames present in the copy. This also applies to
`restore.gpkg` in GEDCOM companion folders and ZIP files. If you prepared an
older filtered copy, recreate it before sharing rather than assuming that
omitting a person also removed their metadata.

In a filtered tree, looking up a Gramps ID or going to the Home Person uses
the same selection as opening the record from the list. Excluding a birth or
death leaves that role empty in the copy. It does not assign the next event
in the list to that role. Check both event roles and linked notes before
sharing a copy made with an earlier version.

To check a downloaded tree without importing it, select a person and choose
**Connections → Record search → GEDCOM · compare a local tree**. You can also
choose **Compare local GEDCOM** from a service with an import button.

1. Leave the field blank to match a primary or alternative name, ignoring
   case and spacing. To search for variations, type parts of one name. You
   can use this second option without a selected person.
2. Choose a local, uncompressed UTF-8 GEDCOM 5.5.1 or 7.0 file up to 8 MiB.
   Gramps screens eligible matches in pages of 50, in file order. It requires
   an explicit death date before this year and skips recognised restrictions
   and ambiguous entries. A missing result does not establish that the person
   is absent. The preview is not a privacy audit or a full import.
3. Use **Next page** and **Previous page** to review more matches. Moving
   between pages clears selection and approval, not saved decisions. If the
   file changes, choose it again to start a new comparison.
4. Compare names, dates, places and immediate family. Type a relative's name
   to filter the current page. **Only results with a matching relative**
   appears when screening finds a shared name and role for some but not all
   of the visible results. Changing the filter clears previous approvals.
5. Reject, ignore, defer or reopen a lead locally. After review, add a
   private citation to retain the file's SHA-256
   fingerprint and record ID. Keep the original file to find the record again.
   No file path, people, events or media are imported, and nothing is uploaded.

The preview uses the first eligible name for each linked relative. It checks
both directions of a family link in the same file and omits disputed,
restricted or incomplete links. It does not assume a marriage, biological
relationship or identity. An absent name is not evidence against a match.
The same limits apply when comparing a downloaded Genealogy Online publication.

For **Family Echo**, select a person and choose **Preview locally** to see
the exact GEDCOM for a small diagram. It can include the person, birth
parents and grandparents, using only the main parental families. The
diagram contains names, death indicators and relationships, not dates or
sources. Review every line before confirming permission and choosing **Send
once**. This sends the diagram to Family Echo, **not** the exported file.
Opening the returned link is a separate action. Treat it as private.
The [provider](https://www.familyecho.com/?page=api) describes a 24-hour
viewer and retention for up to seven days. Clearing the panel is not a
request for remote deletion.

**Connections → Services → Publish a branch online → GEDBAS** is separate
from the local file assistants. This is public publication, not a backup or
two-way synchronisation. Use only a branch you have permission to publish.

1. Select a saved person. Leave **New publication** selected to create a
   separate file. Enter a public title and description. Set the number of
   generations of parents from zero to six (at most 127 people including the
   selected person). **Preview publication** works without a key or network.
2. Review the entire GEDCOM. It uses public primary names and public,
   unqualified Gregorian death years before this year, plus eligible public
   birth years. Only recorded birth parents in main families are followed.
   A private or ineligible link ends that path. Repeated ancestors stop the
   preview. Local identifiers, contact details, notes, places, sources and
   media are not copied. Do not put sensitive details in the public fields.
3. For an existing file, **Load my files** sends only the GEDBAS key.
   Select the file by number, check its title, revision and record counts,
   then prepare a new preview. **Replacement overwrites the whole online
   file**, including records outside this branch. Back it up first. If you
   are unsure, create a new publication instead.
4. Enter your key in the masked field, not in an environment file. Use the
   same key that loaded an existing file and type the exact file number for
   replacement. Review the download setting: off still means public records.
   Confirm permission and choose **Publish new file** or **Replace file**.
   Gramps rechecks the saved branch and, for replacements, the online listing.
   It cannot lock the remote file against simultaneous edits.
5. Check the result on GEDBAS. Clearing the panel cannot undo a request
   already sent. If a reply is missing, check your files before retrying.
   Gramps does not automatically retry publication or save the key.

The [GEDBAS upload interface](https://discourse.genealogy.net/t/upload-vom-einem-programm-aus/831048)
was exercised with intercepted requests and fictional responses, not a live
account. Your provider must issue a key and allow publication.

For an offline comparison choose **Services → FreeBMD → Review CSV or TSV**.
Choose one UTF-8 results file with column headings and up to 50 rows. Select
the full name or surname column and, if separate, the given names. Choose
**Compare results**. Gramps does not send the file or search the website.
An index quarter or district is not a person's birth or death date or place.
Check every field in the preview: the private citation includes the displayed
row, which can name other people. **Clear file** dismisses the comparison;
it does not delete the download. Use **Import** for a GEDCOM file instead.

For an online **Record search**, choose a catalogue and enter only terms you can share.
Check the destination and approve sending those fields. Changing a field
withdraws consent. Cancellation discards replies but cannot recall a sent
request. Search without a person to inspect results, or select a person first
to compare the provider's listing with the local record. An empty result,
a withheld listing and a service refusing access are different outcomes.

For **Gallica**, choose **All metadata**, **Document title** or **Creator**.
Enter plain words and approve the search. Changing the field or its text
withdraws that approval. Allow seven seconds between requests; other people
on your network may also be using the service. Open the document link to
check its contents and reuse conditions. A name in the title or a creator
credit is not evidence that you have found your relative. The desktop reads
metadata only, not the images or OCR. Outside Windows, the optional `gallica`
wheel extra supplies `lxml`. On Windows, use the GTK distribution's `lxml`
with libxml2 2.15.4 or newer. If the parser is missing or unsuitable, Gramps
offers a link to the Gallica home page instead of sending your search.

**Trove**, **Europeana**, **DPLA**, **Archives Portal Europe** and the
**US National Archives** each need a separate API key. Select **API access
and terms** to check the provider's
requirements. Use your own approved key in the masked field, never a password
or a key in the search box. Each page you request may use your quota. Gramps
does not save the key to the tree, preferences or a file. **Clear search**,
changing service or selection, or leaving the search panel clears the field.
The provider may retain requests. These searches do not sign in to a website,
download scans or change a remote record.

For **Archives Portal Europe**, choose **Search records** for archival
descriptions or **Search names** for people, families and organisations.
Only names explicitly listed for a person enter the comparison. A register's
date range is not a person's lifespan. Check the holding archive and its
reference in the portal. **Open Archives Portal Europe** opens the home page,
not an individual listing. Adding a private citation saves the listing title
and portal reference, not new facts or a copy of the document.

Trove shows newspaper and gazette listings. An issue date is not a birth,
marriage or death date. A private Trove citation records the article reference
and link rather than copying the listing text. Europeana identifies the
contributing institution. DPLA lists item titles and holding institutions.
Follow the DPLA item link to check the original and its rights. A name in
the title is not treated as a person's name for matching.
For the US National Archives, follow the archival
description to check availability. If no further page is available, narrow
the search rather than treating the visible page as the whole collection.

For **Geni**, select **Search by name** or **Find profile by ID** under
**Connections → Services → Geni**. Enter a name or the numeric part of a Geni
API profile ID, not a web address. Enter an authorised access token, never
your password. Check the destination and confirm before sending. Name search
reviews only the first page, up to ten results. Only public profiles explicitly
marked deceased are shown. Compare birth and death dates and places when
provided. Approximate dates do not count as exact year matches. Check the
profile ID and link: sharing a name does
not establish identity. You can add a private citation after reviewing a result.
Switching searches clears the token and consent. Successful responses have
been simulated with fictional data; live authenticated access is unverified.

For **Open Archives**, narrow a name search by event place, birthplace,
role or two-letter country code. Select an archive to search just there,
or tick **Exclude the selected archive** to search elsewhere. Sort by name,
role, event, date, place or source in either direction. Changing a field
withdraws consent. These filters are not carried to
transcriptions, matches or another service. Already have a record? Choose
**Look up a record**, enter `archive:identifier` or its public Open Archives
record link and confirm. Gramps sends the two identifiers to the API, not the
link or a person from your tree. Links with query strings are not accepted.

For births, marriages and deaths, use the separate record searches. Enter
both partners' names for a marriage. You can narrow all three by year and
place, and births by province. A place or date on the listing describes
the event, not necessarily the participant. Check the original before
attaching a citation.

For **WikiTree**, search by name or choose **Find profile by ID** and enter
the ID, not the full web address. Gramps shows only public or open profiles
marked as not living. Choose **Parents**, **Siblings**, **Spouses** or
**Children** to request one group for the displayed profile. Choose
**Ancestors** (up to four generations) or **Descendants** (up to two) to
review a branch instead. The branch search checks up to 100 returned profiles
and stops at missing, private or living people. These are limits on a single
WikiTree lookup, not on the depth of your local family chart. No one in
your tree is sent. Compare a relative with the person currently selected
in Gramps. Check that selection before adding a citation. A listing is a
lead, not proof of a relationship. **Back to listings** restores the
original results without sending another request.

Under **Connections → Accounts → Genealogy Online**, choose how to compare
a publication. Both options require a numeric publication ID, an authorised
API access token and your approval. Never enter your password. Changing the
operation clears the token and consent.

If you already know the ID, enter it directly. Otherwise, with basic read
access, choose **List my publications**. This sends only your token to
Genealogy Online. It does not send the name, read a tree or start a search.
Check the number and title, especially if two titles are the same. Choose
**Use publication ID** and review the search fields before giving permission.
Gramps shows how many publications the service returned. If yours is missing,
enter its ID manually. Editing the token clears an ID chosen from the list.

- **Search a publication by name** sends the name you type, publication ID,
  page number and token to the provider. This requires basic read access.
  Choose **Next page** to request another page, not the entire tree.
- **Compare a publication** requires permission to download the GEDCOM.
  Only the publication ID, uncompressed file option and token go to the
  service. The name stays on this computer. Gramps reads the whole file
  in memory without saving it or importing people.

The GEDCOM preview accepts UTF-8 GEDCOM 5.5.1 or 7 up to 8 MiB. It excludes
restricted entries and people without a supported death date before this
year. Use **Next page** and **Previous page** to review 50 matches at a time
without downloading the file again. For three or more pages, enter the page
number and press Enter or choose **Go to page**. This works for local GEDCOM
files too. Changing pages clears your comparison and citation approvals.

Gramps keeps the screened matches and their direct family labels in memory
while you review the results. It discards the download itself. Changing the
name, publication ID or token clears the results. Starting another search
downloads the publication again. A private citation references the
publication, file fingerprint and record ID. It does not copy the person's
facts or prove a relationship. **Undo** removes the citation. Leave the
panel to clear the token and results. This is not a website hint feed.
Without API access, compare an authorised GEDCOM file locally instead.

For **Open Archives**, choose name search or record matches. A date in the
result title describes the document's event. It is not necessarily the birth
or death of the person you are researching. **Load
participants** sends the displayed archive and record identifiers, not the
selected person. Choose a participant before comparing names, occupations
or places. A witness to a birth is not the child. **Back to listings**
restores your original result without another request. **Search
transcriptions** finds text fragments instead of people. Optionally select
an archive, collection and inventory or enter inventory years. **Read full
transcription** sends the displayed page ID in a separate request. If you
already have the ID or public page link, use **Read a transcription by ID**.
Find words on the page locally with Enter, **Previous occurrence** or
**Next occurrence**. Check the original before relying on a transcription.
Private citations save the page title and link, not the excerpts or text.

Choose **New or reopened results only** to work through one page. A local
decision moves you to the next visible result, or back one if you reached
the end. **Clear page filters** restores the list without another request.
To revisit a deferred result, clear the filters. To reconsider an ignored
or rejected result, also select **Include hidden and rejected results** and
choose **Reopen** on that result. These choices do not change the website.

The page keeps your local filter when you make a decision or return from
participants, relatives or a transcription. Filters do not pass to the
follow-up request or the next page. Changing the list clears previous
comparisons and citation approvals. If a decision was saved but the list
could not refresh, search again to see it rather than repeating the action.

After inspecting the listing, choose **Add private citation** to create a
private source and citation for the selected person. It does not edit names or dates,
merge people or accept a website hint. Undo removes the addition. Local
feedback is separate from tree history. The **Hints** tab keeps approved
FamilySearch lookups separate; review and decide on FamilySearch itself.

**Already cited** means a citation attached directly to this person has
the same record reference. It does not mean the people match. A page with
both new and cited records offers **Hide records already cited for this
person**. This filter runs locally. Clear it to compare the records again.
When several participants share one archive record, compare them separately
and cite the document once. If a citation cannot be checked, you can still
compare the results, but Gramps will not offer to add them. Check the
person's sources before repeating the review.

To compare more than one record, choose **Select for comparison**, pick
another result from the list and repeat. Compare two or three results on
the current page, including rows from a local FreeBMD file. On a narrow
screen the cards stack. Check each original and tick its review box before
choosing **Add selected private citations**. One Undo removes the group.
This does not accept an online match or create a relationship. Changing
the selection resets the review boxes. Changing page, person, filter or
review decision clears the comparison. **Clear comparison** keeps the
current results without repeating the search.

The **Hint review queue** reads saved reviews locally. Filtering the loaded
page does not repeat the disk scan. **Refresh local history** reads it again.
If the journal is unavailable, retry after restoring access. Gramps will
not treat an unreadable rejection as permission to apply a match.

**Check and Repair** retains references when media availability cannot be
checked. If a missing file reappears while the dialog is open, the earlier
removal or replacement choice no longer applies.

When exporting without private records, Gramps also filters bookmarks and
internal note links to hidden records. It cannot determine whether public
note text, media or external links contain sensitive details. Review those
before sharing a file.

For the Windows x64 desktop, use **Gramps-Setup.exe** from this fork's
prerelease, not the source ZIP or Python wheel. Back up trees and media,
close Gramps and choose **Upgrade/update** to keep the existing profile.
A **separate installation** starts with an empty profile. The installer is
unsigned; compare the download's SHA-256 with the published digest. Do not
use the withdrawn R13 build or the obsolete R28 application-only updater.
See the [developer guide](docs/developer_guide.rst) for packaging details.

```mermaid
flowchart TD
    subgraph Desktop workspace
        Library[Family trees] --> Desk[Research desk or widgets]
        Navigation[Research sidebar] --> Find[Local view and tool finder]
        Find -->|Registered view| Views[Native view manager]
        Find -->|Existing action| Actions[Window or application permissions]
        Desk --> OpenTree{Still the same open tree?}
        OpenTree -->|No| Library
        OpenTree -->|Yes| Person[Native person workspace]
        Person --> Branch[Local chart and in-branch search]
        Branch --> Positions[All displayed generations and layout positions]
        Positions --> Overview[Branch overview and keyboard jumps]
        Positions --> Card
        Overview --> Card
        Person --> Evidence[Source catalogue and original evidence]
        Desk --> Services
    end
    subgraph Catalogue review
        Services[Filter local services by task] --> Route{Which action?}
        Route -->|GEDBAS| PublicBranch[Screen saved branch and show exact GEDCOM]
        PublicBranch -->|Confirmed new file| RecheckBranch[Recheck selection and branch]
        PublicBranch -->|Confirmed replacement| OwnedFile[Verify key, file number and online revision]
        OwnedFile --> RecheckBranch
        RecheckBranch -->|Unchanged| SendOnce[Publish once and inspect the receipt]
        Route -->|FamilySearch| Native[Account or linked hint review]
        Route -->|Catalogue, match or profile| Terms
        Card[Chart card → Records] -->|Local comparison target| Current
        Card -->|Blank form| Terms
        Terms -->|Open Archives record key| Validate[Check key or canonical link]
        Validate --> ConsentSearch
        Route -->|Manual exchange| Download
        File[Local FreeBMD CSV or TSV] --> Columns[Choose name columns]
        Columns --> Current
        Download[Local GEDCOM] --> Eligible[Check format, restrictions and death date]
        Eligible --> Names[Match selected names or typed fragments locally]
        Eligible --> Family[Check reciprocal family links and restrictions]
        Family --> Index
        Eligible --> Index[Temporary name and event-year fingerprints and file positions]
        Index --> Cards[Flag exact names on this branch]
        Cards -->|Review selected person| Digest
        Cards -->|Optional shared birth or death year| Digest
        Cards -->|Optional shared relative name and role| Digest
        Names --> Current
        Names -->|Another page| Digest{Same file fingerprint?}
        Digest -->|Yes| Current
        Digest -->|No| Discard
        Terms[Manual terms and destination] --> ConsentSearch{Send this page?}
        Branch[Selected public branch] --> Diagram[Local GEDCOM preview]
        Diagram --> Confirm{Permitted and reviewed?}
        Confirm -->|Send once| Viewer[Temporary Family Echo viewer]
        ConsentSearch -->|Yes| Worker[Bounded request to selected provider]
        Worker -->|Geni| Public[Check public, deceased and profile identity]
        Public --> Current
        Worker -->|Gallica| MetadataOnly[Check XML and document identifiers]
        MetadataOnly --> Current
        Worker -->|Archives Portal Europe| Portal[Separate personal names from archive descriptions]
        Portal --> Current
        Worker --> Current{Same person and tree revision?}
        Current -->|No| Discard[Discard reply]
        Current -->|Yes| Compare[Compare on the desktop]
        Compare -->|Load participants| Key[Archive and record identifiers only]
        Key --> Worker
        Worker -->|Genealogy Online ID and token| Snapshot[Read authorised GEDCOM in memory]
        Snapshot -->|Filter names locally| Current
        Worker -->|Genealogy Online name and page| Listings[Read one authorised page]
        Listings --> Current
        Compare -->|Choose one group or branch| Wiki[WikiTree ID and relationship scope]
        Wiki --> Worker
        Compare -->|Back to listings| Prior[Restore the local page]
        Compare --> Feedback[Local hashed review reference]
        Compare --> Cite{User reviewed the listing?}
        Cite -->|Add private citation| J
        Compare --> Group[Select two or three results on this page]
        Group --> Approval{Every record reviewed?}
        Approval -->|Yes| Attach[Recheck person, decisions and duplicate links]
        Attach -->|All eligible| J
        Approval -->|No| Compare
        Linked[Approved FamilySearch session and linked ID] --> Metadata[Pending match metadata]
        Metadata --> Site[Review on FamilySearch]
        Linked --> Push[Compare public values and dates]
        Push --> Authorise{Selection, account, tree and revision current?}
        Authorise -->|No| Discard
        Authorise -->|Yes| Submit[Submit approved GEDCOM X changes or memory]
        Submit -->|Confirmed identity| SaveLink[Save one local link in a transaction]
        Submit -->|Uncertain| Inspect[Check FamilySearch before retrying]
        Receipts[Local review journal] --> Queue[Read a bounded page off the GTK thread]
        Queue --> Scope{Same tree and account?}
        Scope -->|Yes| Local[Queue and chart badges]
        Scope -->|No| Discard
    end
    A[Selected SQLite tree] --> B[Check storage]
    A --> C[Open read-only]
    A --> D[Open for editing]
    B --> E[Worker: read-only SQLite quick check]
    E --> F{Same active request?}
    F -->|Yes| G[Show result and recovery options]
    F -->|No| H[Discard late result]
    C --> I[GTK review with read-only connection]
    D --> J[Begin write transaction]
    J --> K{Commit succeeds?}
    K -->|Yes| L[Publish undo and view changes]
    K -->|No| M[Roll back pending work]
    L --> U{Undo or redo requested?}
    U -->|Yes| V{Stored record matches the snapshot?}
    V -->|No| W[Roll back history operation and keep newer edits]
    V -->|Yes| X[Apply the change and move the history entry after commit]
    N[Closed Berkeley tree] --> O{User approves upgrade?}
    O -->|Yes| P[Write and verify independent ZIP]
    P --> Q[Convert and upgrade private SQLite stage]
    Q --> R{Storage valid and source unchanged?}
    R -->|Yes| S[Publish SQLite and switch backend last]
    S --> A
    O -->|No| T[Keep original tree]
    R -->|No| T
    subgraph Record storage
        Row[Stored record] --> Format{Storage column}
        Format -->|JSON| Decode[Validate UTF-8, unique fields and numeric ranges]
        Format -->|Legacy blob| Legacy[Read one restricted legacy value]
        Decode --> Type[Restore the expected record type]
        Legacy --> Type
        Type --> Editor[Native record and editor]
        X --> Journal[Check snapshot type and handle before writing]
        Journal --> Index[Update row and secondary fields together]
    end
    subgraph Tree removal
        Selection[Selected catalogue entry] --> Snapshot[Capture folder and name marker]
        Snapshot --> Consent{Confirmed and unchanged?}
        Consent -->|No| Stop[Leave tree alone]
        Consent -->|Yes| Inspect[Close selected tree and inspect all entries]
        Inspect --> Safe{Only direct folders and regular files?}
        Safe -->|No| Stop
        Safe -->|Yes| Delete[Recheck each entry and remove name marker last]
        Delete -->|Interrupted| Recovery[Report partial result and require fresh consent]
        Delete -->|Removed| Recent[Update recent trees]
    end
    subgraph Reports
        Entry[Edit destination] --> Picker{Confirm a current choice?}
        Picker -->|No| Unchanged[Keep current entry]
        Picker -->|Yes| Target[Update destination only]
        Target --> Options[Review scope and privacy]
        Options --> Generate[Request report generation]
        Generate --> Validate[Validate destination and replacement consent]
    end
    subgraph Add-ons
        Archive[Local archive] --> Review[Worker verifies and counts members]
        Review --> Inventory[Read-only inventory and digest]
        Catalogue[Enabled catalogues] --> Choice[Explicit install or update]
        Choice --> Requirements[Check requirements and installation preference]
        Requirements --> Register[Run trusted registration code and check compatibility]
        Register --> Stage[Stage add-on files on the destination volume]
        Stage --> Publish{All replacements successful?}
        Publish -->|No| Restore[Attempt to restore prior files and report failure]
        Publish -->|Yes| Activate[Rescan and activate or request restart]
    end
```

The [developer guide](docs/developer_guide.rst) covers the storage API,
profile isolation and builds. [`.env.example`](.env.example) lists local
Windows source-run settings, not application credentials. Gramps does not
load this file automatically. Set the variables in the launching process,
using a fresh absolute `GRAMPSHOME` for fictional test trees.
Keep test profile, cache and temporary directories separate from any working
tree or backup. The [23-area regression map](docs/desktop7_coverage.rst) lists
the workflow checks and where interactive verification is still needed.

For automated reports, check the process exit status before using the result.
A failed report or an explicit import or export failure stops later actions.
If endnotes cannot be formatted, check the selected citation formatter in
Preferences. When reporting a rendering problem, include the renderer and
status or stage rather than sharing the family graph or your file paths.
If Undo reports a newer edit, reopen the tree and review the current record.
Undo is local to an editing session, not a substitute for a backup.

Windows Portable Setup
======================
Releases of this desktop edition provide a single-file unsigned Windows
installer (`Gramps-Setup.exe`) bundling Python 3.14, GTK 3 and compiled
translations. The accompanying `setup-info.json` records the catalogue count:

* **Upgrade / update an existing installation**: replaces managed programme
  files in place while preserving your `profile/` folder, family trees,
  backups and settings. Failed updates roll back automatically. Close any
  running `Gramps.exe` in the target folder before updating.
* **Install as a separate programme**: installs into a new folder with an
  isolated empty `profile/`, separate shortcuts, and an independent uninstaller
  (`Gramps-Uninstall.exe`) that preserves `profile/` unless removal is
  explicitly requested.
* **Silent CLI installation**:
  * `Gramps-Setup.exe --quiet --mode separate --target "C:\Path\To\Gramps"`
  * `Gramps-Setup.exe --quiet --mode update --target "C:\Path\To\Existing-Gramps"`

See [docs/user_guide.rst](docs/user_guide.rst) and
[docs/developer_guide.rst](docs/developer_guide.rst) for local research
planning, privacy controls, and portable build instructions.

Requirements
============
The following packages **MUST** be installed in order for Gramps to work:

* [**Python**](https://www.python.org/) 3.10 or greater - The programming language used by Gramps.
* [**GTK**](https://www.gtk.org/) 3.24 or greater - A cross-platform widget toolkit for creating graphical user interfaces.
* [**pygobject**](https://wiki.gnome.org/Projects/PyGObject) 3.12 or greater - Python Bindings for GLib/GObject/GIO/GTK+

The following three packages with GObject Introspection bindings (the gi packages)

* [**cairo**](https://cairographics.org/) 1.14.0 or greater - a 2D graphics library with support for multiple output devices.
* [**Pycairo**](https://github.com/pygobject/pycairo) 1.13.3 or greater - GObject Introspection bindings for cairo.
* [**pango**](http://www.pango.org/) - a library for laying out and rendering of text, with an emphasis on internationalization.
* [**pangocairo**](http://www.pango.org/) - Allows you to use Pango with Cairo.
* [**librsvg2**](http://live.gnome.org/LibRsvg) - (SVG icon view) a library to render SVG files using cairo.

Record storage uses Python's standard JSON library. The wheel requires Requests
2.34.2 or newer, Certifi 2026.11.20 or newer, urllib3 2.8 or newer within 2.x,
and keyring 25.7 or newer. These dependencies are separate from GTK bindings.

The following package is needed for full translation of the interface
to your language:

*   **language-pack-gnome-xx**

 Translation of GTK elements to your language, with
 xx your language code; e.g. for Dutch you need
 language-pack-gnome-nl. The translation of the
 Gramps strings is included with the Gramps source.


The following packages are **STRONGLY RECOMMENDED** to be installed:
--------------------------------------------------------------------
*  [**osmgpsmap**](https://nzjrs.github.io/osm-gps-map/)

 Used to show maps in the [Geography Category](https://gramps-project.org/wiki/index.php?title=Gramps_6.0_Wiki_Manual_-_Categories#Geography_Category).
 It may be osmgpsmap, osm-gps-map, or python-osmgpsmap,
 but the Python bindings for this must also be present, so gir1.2-osmgpsmap-1.0.
 Without this the GeoView will not be active.

* [**Graphviz**](https://www.graphviz.org)

  Enable creation of graphs using Graphviz engine.
  Without this, three reports cannot be run.
  The package name is usually graphviz or python3-pygraphviz.

* [**PyICU**](http://pyicu.osafoundation.org/)

 Improves localised sorting in Gramps. In particular, this
 applies to sorting in the various views and in the
 Narrative Web output. It is particularly helpful for
 non-Latin characters, for non-English locales and on MS
 Windows and Mac OS X platforms. If it is not available,
 sorting is done through built-in libraries. PyICU is
 fairly widely available through the package managers of
 distributions.
 (These are Python bindings for the ICU package
 https://pypi.python.org/pypi/PyICU/).

* [**Ghostscript**](https://www.ghostscript.com)

  Used by Graphviz reports to help create PDF files.

* [**python-imagesize**](https://pypi.org/project/imagesize/)

 Provides better image processing performance. If this module is not available,
 we continue to use Gdk. This provides a real improvement when we need to
 process many big images.


The following packages are optional:
------------------------------------
* [**berkeleydb**](https://pypi.org/project/berkeleydb/) or an existing
  [**bsddb3**](https://pypi.org/project/bsddb3/) installation

Only needed to convert older Berkeley DB trees to SQLite. Windows Setup
bundles `berkeleydb` with the community `libdb` library. The Python wheel
does not install a native database engine. See `docs/developer_guide.rst`
for the exact sources, build instructions and compatibility limits.

* **gspell**

 Enable spell checking in the notes.

* [**rcs**](https://www.gnu.org/software/rcs/)

 The GNU Revision Control System (RCS) can be used to
 [archive a family tree](https://gramps-project.org/wiki/index.php?title=Gramps_6.0_Wiki_Manual_-_Manage_Family_Trees#Archiving_a_Family_Tree).
 Multiple revisions of your family trees can be managed.
 Only rcs is needed, NO python bindings are required.

* [**Pillow**](https://python-pillow.org) 13 or newer. Use Python 3.11 or newer
  for the `image` and `all` extras; the core still supports Python 3.10.

 The friendly Python Image Library fork is needed to crop
 images and also to convert non-JPG images to
 JPG so as to include them in LaTeX output.
 The package name is usually python-pillow or python3-pillow.

* [**gexiv2**](https://wiki.gnome.org/Projects/gexiv2) 0.5 or greater

 Enables Gramps to manage Exif metadata embedded in your
 media.

* [**ttf-freefont**](https://savannah.gnu.org/projects/freefont/)

 Provides genealogical symbols and more fonts for reports

* **geocode-glib**

 A library use to associate a geographical position (latitude, longitude)
 to a place name. This is used if you already have osmgpsmap installed.
 If installed, when you add or link a place from the map, you have a red line
 at the end of the table for selection.
 The package name is usually gir1.2-geocodeglib-1.0 or geocode-glib.

* [**fontconfig**](https://www.freedesktop.org/wiki/Software/fontconfig/)

 Python bindings of fontconfig are required for displaying
 genealogical symbols

* [**pycountry**](https://pypi.org/project/pycountry/)

 Used to validate ISO language codes.


Optional packages required by Third-party Addons
------------------------------------------------

**[Third-party Addons](https://gramps-project.org/wiki/index.php?title=Third-party_Plugins) are written by users and developers and unless stated are not officially part of Gramps.**

Prerequistes required for the following Addons to work:

* [**Family Sheet**]( https://gramps-project.org/wiki/index.php?title=Family_Sheet ) - Requires: Pillow
* [**Graph View**]( https://gramps-project.org/wiki/index.php?title=Graph_View ) - Requires: PyGoocanvas and Goocanvas (python-pygoocanvas, gir1.2-goocanvas-2.0).
* [**Network Chart**]( https://gramps-project.org/wiki/index.php?title=NetworkChart ) - Requires: networkx and pygraphviz
* [**PedigreeChart**]( https://gramps-project.org/wiki/index.php?title=PedigreeChart ) - Can optionally use - numpy if installed


No longer needed:
-----------------
* Since Gramps 5.2:
   **xdg-utils**

* Since Gramps 4.2:
   **gir-webkit**

* Since Gramps 4.0:
   **pygoocanvas, pygtk, pyexiv2**

* Since Gramps 3.3:
   **python-enchant Enchant**

* Since Gramps 3.2:
   **python glade bindings**

* Since Gramps 3.1:
   **yelp** - Gnome help browser. No offline help is shipped see Gramps website for User manual


Documentation
-------------

The [upstream Gramps User Manual](https://www.gramps-project.org/wiki/index.php?title=User_manual)
describes the retained native workflows. Its Gramplet terminology corresponds to
Research Widgets in this edition.


Bug Tracker
-------------

The Gramps [upstream Bug Tracker](https://gramps-project.org/bugs/my_view_page.php)
tracks the original project's bugs. It is not a Gramps support
endpoint; identify the edition and upstream version when researching an issue.


Translation
-------------

The upstream Gramps translations use [Hosted Weblate](https://hosted.weblate.org/engage/gramps-project).
Visible strings in this edition use the same translation infrastructure.
