#include "tmux_source_util.h"

#include <gtest/gtest.h>

#include <optional>
#include <string>
#include <utility>
#include <vector>

using namespace rime::tmux_detail;

namespace {

// Mirrors the real one-exec output: client lines, then the cursor header,
// then the pane dump verbatim.
std::string Blob(const std::string& clients, const std::string& header, const std::string& rows) {
  return clients + header + rows;
}

}  // namespace

TEST(TmuxParse, ReadsHeaderAndRows) {
  auto snap = ParseTmuxOutput(Blob("CLI|1786506891\n", "CUR|%0|7|0|40\n",
                                   "\xE4\xB8\xAD\xE6\x96\x87"
                                   "abc\nsecond\n"));
  ASSERT_TRUE(snap.has_value());
  EXPECT_EQ(snap->pane_id, "%0");
  EXPECT_EQ(snap->cursor_x, 7);
  EXPECT_EQ(snap->cursor_y, 0);
  EXPECT_EQ(snap->pane_width, 40);
  ASSERT_EQ(snap->rows.size(), 2u);
  EXPECT_EQ(snap->rows[0],
            "\xE4\xB8\xAD\xE6\x96\x87"
            "abc");
  EXPECT_EQ(snap->client_activity.size(), 1u);
}

TEST(TmuxParse, MissingHeaderIsRejected) {
  EXPECT_FALSE(ParseTmuxOutput("CLI|123\nno header here\n").has_value());
}

TEST(TmuxParse, ReadsTheFocusEventsMarker) {
  auto on = ParseTmuxOutput("CLI|1\nFOC|1\nCUR|%0|1|0|40\nx\n");
  ASSERT_TRUE(on.has_value());
  EXPECT_TRUE(on->focus_events);

  auto off = ParseTmuxOutput("CLI|1\nFOC|0\nCUR|%0|1|0|40\nx\n");
  ASSERT_TRUE(off.has_value());
  EXPECT_FALSE(off->focus_events);
}

TEST(TmuxParse, FocusEventsDefaultsToOffWhenTmuxDoesNotReportIt) {
  // An older tmux that does not know #{focus-events} renders it empty; the
  // marker line may also be missing entirely. Either way we must not assume on.
  auto empty_value = ParseTmuxOutput("CLI|1\nFOC|\nCUR|%0|1|0|40\nx\n");
  ASSERT_TRUE(empty_value.has_value());
  EXPECT_FALSE(empty_value->focus_events);

  auto absent = ParseTmuxOutput("CLI|1\nCUR|%0|1|0|40\nx\n");
  ASSERT_TRUE(absent.has_value());
  EXPECT_FALSE(absent->focus_events);
}

TEST(TmuxParse, AcceptsBothSpellingsOfAnOnFlag) {
  EXPECT_TRUE(ParseTmuxFlag("1"));
  EXPECT_TRUE(ParseTmuxFlag("on"));
  EXPECT_FALSE(ParseTmuxFlag("0"));
  EXPECT_FALSE(ParseTmuxFlag("off"));
  EXPECT_FALSE(ParseTmuxFlag(""));
}

TEST(TmuxParse, APaneRowStartingWithTheFocusMarkerIsStillARow) {
  auto snap = ParseTmuxOutput("CUR|%1|0|0|80\nFOC|1\n");
  ASSERT_TRUE(snap.has_value());
  EXPECT_FALSE(snap->focus_events);  // the marker came after the header
  ASSERT_EQ(snap->rows.size(), 1u);
  EXPECT_EQ(snap->rows[0], "FOC|1");
}

TEST(TmuxParse, RowThatLooksLikeAHeaderIsStillARow) {
  auto snap = ParseTmuxOutput("CUR|%1|0|0|80\nCUR|%9|3|3|80\n");
  ASSERT_TRUE(snap.has_value());
  EXPECT_EQ(snap->pane_id, "%1");
  ASSERT_EQ(snap->rows.size(), 1u);
  EXPECT_EQ(snap->rows[0], "CUR|%9|3|3|80");
}

TEST(TmuxWidth, WideCharactersCountAsTwoColumns) {
  EXPECT_EQ(DisplayWidth(0x4E2D), 2);  // 中
  EXPECT_EQ(DisplayWidth(0xFF21), 2);  // fullwidth A
  EXPECT_EQ(DisplayWidth(0x0061), 1);  // a
  EXPECT_EQ(DisplayWidth(0x0301), 0);  // combining acute
  EXPECT_EQ(DisplayWidthOf("\xE4\xB8\xAD\xE6\x96\x87"
                           "abc"),
            7);
}

TEST(TmuxSlice, SplitsOnDisplayColumnNotCharacterIndex) {
  const std::string row =
      "\xE4\xB8\xAD\xE6\x96\x87"
      "abc";  // 中文abc, 7 cells
  EXPECT_EQ(SliceBeforeColumn(row, 7), row);
  EXPECT_EQ(SliceBeforeColumn(row, 4), "\xE4\xB8\xAD\xE6\x96\x87");  // 中文
  EXPECT_EQ(SliceAfterColumn(row, 4), "abc");
}

TEST(TmuxSlice, CaretInsideAWideGlyphStopsBeforeIt) {
  const std::string row = "\xE4\xB8\xAD\xE6\x96\x87";  // 中文
  EXPECT_EQ(SliceBeforeColumn(row, 3), "\xE4\xB8\xAD");
}

TEST(TmuxSlice, ColumnsPastTheTrimmedRowAreBlanks) {
  // Measured: tmux reports x=10 while the captured row is only 7 cells,
  // because it trims trailing blanks. Those columns really are spaces.
  const std::string row =
      "\xE4\xB8\xAD\xE6\x96\x87"
      "abc";
  EXPECT_EQ(SliceBeforeColumn(row, 10), row + "   ");
  EXPECT_EQ(SliceAfterColumn(row, 10), "");
}

TEST(TmuxContext, PlainCaseTakesTheCharacterLeftOfTheCaret) {
  Snapshot snap;
  snap.cursor_x = 7;
  snap.cursor_y = 0;
  snap.pane_width = 40;
  snap.rows = {
      "\xE4\xB8\xAD\xE6\x96\x87"
      "abc"};
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "c");
  EXPECT_EQ(ctx->after, "");
}

TEST(TmuxContext, PrefixCharsReturnsMoreContextForPrediction) {
  Snapshot snap;
  snap.cursor_x = 7;
  snap.cursor_y = 0;
  snap.pane_width = 40;
  snap.rows = {
      "\xE4\xB8\xAD\xE6\x96\x87"
      "abc"};
  auto ctx = ExtractContext(snap, 8);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before,
            "\xE4\xB8\xAD\xE6\x96\x87"
            "abc");
}

TEST(TmuxContext, CaretAtColumnZeroFollowsAWrappedRowAbove) {
  // Row above is exactly pane_width, so the line wrapped and the previous
  // row's tail really is adjacent to the caret.
  Snapshot snap;
  snap.cursor_x = 0;
  snap.cursor_y = 1;
  snap.pane_width = 4;
  snap.rows = {"abcd", ""};
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "d");
}

TEST(TmuxContext, CaretAtColumnZeroAfterAShortRowIsAFreshLine) {
  // Row above is shorter than pane_width, so it ended with a real newline.
  // Guessing "d" here would glue two unrelated lines together.
  Snapshot snap;
  snap.cursor_x = 0;
  snap.cursor_y = 1;
  snap.pane_width = 40;
  snap.rows = {"abcd", ""};
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "");
}

TEST(TmuxContext, NonBreakingSpaceFromThePromptNormalizesToASpace) {
  // powerlevel10k-style prompts pad with U+00A0; AutoSpacer must see a blank.
  Snapshot snap;
  snap.cursor_x = 2;
  snap.cursor_y = 0;
  snap.pane_width = 40;
  snap.rows = {"\xE2\x9D\xAF\xC2\xA0"};  // ❯ + nbsp
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, " ");
}

TEST(TmuxContext, CursorRowOutOfRangeIsRefused) {
  Snapshot snap;
  snap.cursor_x = 0;
  snap.cursor_y = 5;
  snap.pane_width = 40;
  snap.rows = {"only one row"};
  EXPECT_FALSE(ExtractContext(snap, 1).has_value());
}

TEST(TmuxContext, CursorColumnPastThePaneWidthIsRefused) {
  // `std::atoi` on a malformed header will return anything at all, and
  // SliceBeforeColumn materialises the blanks tmux trimmed -- so an unbounded
  // column is a multi-gigabyte allocation on the input thread.
  Snapshot snap;
  snap.cursor_x = 2000000000;
  snap.cursor_y = 0;
  snap.pane_width = 40;
  snap.rows = {"hello"};
  EXPECT_FALSE(ExtractContext(snap, 1).has_value());

  snap.cursor_x = 41;
  EXPECT_FALSE(ExtractContext(snap, 1).has_value());
}

TEST(TmuxContext, CursorColumnExactlyAtThePaneWidthIsAccepted) {
  // The caret legally sits one past the last cell just before a wrap.
  Snapshot snap;
  snap.cursor_x = 5;
  snap.cursor_y = 0;
  snap.pane_width = 5;
  snap.rows = {"hello"};
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "o");
}

TEST(TmuxContext, NegativeCursorColumnIsRefused) {
  Snapshot snap;
  snap.cursor_x = -1;
  snap.cursor_y = 0;
  snap.pane_width = 40;
  snap.rows = {"hello"};
  EXPECT_FALSE(ExtractContext(snap, 1).has_value());
}

TEST(TmuxContext, NonPositivePaneWidthIsRefused) {
  // A zero width is what an unparseable header field decays to; without a
  // width there is nothing to bound the column against.
  Snapshot snap;
  snap.cursor_x = 3;
  snap.cursor_y = 0;
  snap.pane_width = 0;
  snap.rows = {"hello"};
  EXPECT_FALSE(ExtractContext(snap, 1).has_value());
}

TEST(TmuxContext, ImplausiblePaneWidthIsRefused) {
  // The exact repro that motivated kMaxPaneWidth: a header of
  // CUR|%0|2000000000|0|2000000000 passes every *other* guard --
  // pane_width > 0, cursor_x >= 0, cursor_x <= pane_width -- because both
  // fields are equally huge std::atoi output. Without an upper bound on
  // pane_width alone, this reaches SliceBeforeColumn and tries to append
  // ~2e9 blank characters on the input thread.
  Snapshot snap;
  snap.cursor_x = 2000000000;
  snap.cursor_y = 0;
  snap.pane_width = 2000000000;
  snap.rows = {"short row"};
  EXPECT_FALSE(ExtractContext(snap, 1).has_value());
}

TEST(TmuxContext, WidePaneWithinTheBoundIsStillAccepted) {
  // A real wide terminal -- an ultrawide or a 4K display at a small font --
  // can plausibly reach several hundred columns. The bound must not reject
  // ordinary use to guard against implausible ones.
  const int width = 400;
  Snapshot snap;
  snap.cursor_x = width;
  snap.cursor_y = 0;
  snap.pane_width = width;
  snap.rows = {std::string(static_cast<size_t>(width) - 1, 'x') + "y"};
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "y");
}

TEST(TmuxAmbiguity, SingleClientIsNeverAmbiguous) {
  EXPECT_FALSE(ClientsAreAmbiguous({1786506891}));
}

TEST(TmuxAmbiguity, DistinctActivityPicksAWinner) {
  EXPECT_FALSE(ClientsAreAmbiguous({1786506891, 1786506800}));
}

TEST(TmuxAmbiguity, TiedActivityRefuses) {
  // client_activity has one-second granularity; a tie means we genuinely
  // cannot tell which terminal the keyboard is pointed at.
  EXPECT_TRUE(ClientsAreAmbiguous({1786506891, 1786506891}));
}

TEST(TmuxVerdict, OneAttachedClientIsAccepted) {
  // A single client is unambiguous whatever focus-events says -- there is
  // nothing for tmux to pick between.
  EXPECT_EQ(JudgeClients({1786506891}, true), ClientVerdict::kAccept);
  EXPECT_EQ(JudgeClients({1786506891}, false), ClientVerdict::kAccept);
}

TEST(TmuxVerdict, NoAttachedClientIsRefused) {
  // `display-message -p` with no target still answers by falling back to the
  // most-recently-used session, so an empty client list means we would be
  // reading a pane nobody is looking at: the user types at a bare shell while
  // a tmux session sits detached, and AutoSpacer gets the detached pane.
  EXPECT_EQ(JudgeClients({}, true), ClientVerdict::kNoClientAttached);
  EXPECT_EQ(JudgeClients({}, false), ClientVerdict::kNoClientAttached);
}

TEST(TmuxVerdict, MultipleClientsWithFocusEventsOffAreRefused) {
  // Distinct activity timestamps look decisive, but with focus-events off they
  // track "last typed into", not "focused" -- so tmux answers confidently from
  // the wrong pane. That is worse than a tie, not better.
  EXPECT_EQ(JudgeClients({1786506891, 1786506800}, false), ClientVerdict::kFocusEventsOff);
}

TEST(TmuxVerdict, MultipleClientsWithFocusEventsOnFollowActivity) {
  EXPECT_EQ(JudgeClients({1786506891, 1786506800}, true), ClientVerdict::kAccept);
  EXPECT_EQ(JudgeClients({1786506891, 1786506891}, true), ClientVerdict::kAmbiguousClients);
}

TEST(TmuxArgs, NoSocketOmitsDashS) {
  auto args = BuildTmuxArgs("");
  EXPECT_EQ(std::find(args.begin(), args.end(), "-S"), args.end());
}

TEST(TmuxArgs, SocketAddsDashSAsItsOwnPairOfElements) {
  auto args = BuildTmuxArgs("/tmp/mysock");
  ASSERT_GE(args.size(), 2u);
  EXPECT_EQ(args[0], "-S");
  EXPECT_EQ(args[1], "/tmp/mysock");
}

TEST(TmuxArgs, EachSemicolonIsItsOwnArgvElement) {
  // tmux's command separator must never be glued onto an adjacent token, or
  // it stops being recognized as a separator at all.
  auto args = BuildTmuxArgs("");
  int semicolons = 0;
  for (const auto& a : args) {
    if (a == ";") ++semicolons;
    EXPECT_EQ(a.find(';'), a == ";" ? 0u : std::string::npos);
  }
  // One per subcommand boundary: list-clients ; display-message(FOC) ;
  // display-message(SCK) ; display-message(CUR) ; capture-pane.
  EXPECT_EQ(semicolons, 4);
}

TEST(TmuxArgs, AsksForFocusEventsInTheSameExec) {
  // A second spawn to read one option would double the per-key cost.
  auto args = BuildTmuxArgs("");
  EXPECT_NE(std::find(args.begin(), args.end(), "FOC|#{focus-events}"), args.end());
}

TEST(TmuxArgs, EveryMarkerIsEmittedBeforeThePaneDump) {
  // ParseTmuxOutput only treats CLI|/FOC|/SCK| specially before the CUR
  // header, so a pane row that starts with a marker stays a row. That only
  // holds if the argv really does put every marker ahead of capture-pane.
  //
  // Matched on the "CUR|" PREFIX, never on the whole header format string:
  // this test is about marker ordering, and spelling the format out here
  // makes adding a field to the header fail a test that has nothing to say
  // about fields. AsksForPaneCurrentCommandLast is where the format belongs.
  auto args = BuildTmuxArgs("");
  auto cli = std::find(args.begin(), args.end(), "CLI|#{client_activity}");
  auto foc = std::find(args.begin(), args.end(), "FOC|#{focus-events}");
  auto sck = std::find(args.begin(), args.end(), "SCK|#{socket_path}");
  auto cur = std::find_if(args.begin(), args.end(),
                          [](const std::string& a) { return a.rfind("CUR|", 0) == 0; });
  ASSERT_NE(cur, args.end());
  EXPECT_LT(cli, cur);
  EXPECT_LT(foc, cur);
  EXPECT_LT(sck, cur);
}

TEST(TmuxArgs, NoDashTAnywhere) {
  // display-message and capture-pane must resolve the *same* current pane;
  // an explicit -t would defeat that.
  auto args = BuildTmuxArgs("/tmp/mysock");
  EXPECT_EQ(std::find(args.begin(), args.end(), "-t"), args.end());
}

TEST(TmuxArgs, ContainsTheThreeSubcommandsInOrder) {
  auto args = BuildTmuxArgs("");
  auto lc = std::find(args.begin(), args.end(), "list-clients");
  auto dm = std::find(args.begin(), args.end(), "display-message");
  auto cp = std::find(args.begin(), args.end(), "capture-pane");
  ASSERT_NE(lc, args.end());
  ASSERT_NE(dm, args.end());
  ASSERT_NE(cp, args.end());
  EXPECT_LT(lc, dm);
  EXPECT_LT(dm, cp);
}

TEST(TmuxClientKey, EmptySocketUsesDefaultTag) {
  EXPECT_EQ(MakeClientKey("", "%3"), "tmux:default:%3");
}

TEST(TmuxClientKey, EmbedsTheConfiguredSocket) {
  EXPECT_EQ(MakeClientKey("/tmp/mysock", "%3"), "tmux:/tmp/mysock:%3");
}

TEST(TmuxClientKey, DifferentPaneIdsProduceDifferentKeys) {
  // The pane id must be load-bearing: AutoSpacer indexes per-client state by
  // this key, so two panes sharing a key would bleed spacing state together.
  EXPECT_NE(MakeClientKey("", "%1"), MakeClientKey("", "%2"));
}

// ---------------------------------------------------------------------------
// Cell styling: telling the buffer apart from the app's own ghost text.
//
// The rows below are the real, measured `capture-pane -p -e` output of codex
// running under tmux (v0.147.0, 2026-08-15). They are what the bug report
// reduces to.
// ---------------------------------------------------------------------------

namespace {

// codex with an EMPTY composer: the prompt marker is bold, then a dim
// placeholder suggestion sits exactly where the caret is (cursor_x = 2).
const std::string kCodexGhostRow = "\x1b[1m\xE2\x80\xBA\x1b[0m \x1b[2mExplain this codebase\x1b[0m";

// codex with REAL text typed and the caret moved back into it (cursor_x = 8).
// Nothing after the prompt marker is styled at all.
const std::string kCodexTypedRow = "\x1b[1m\xE2\x80\xBA\x1b[0m  hello world";

}  // namespace

TEST(TmuxStyle, StripsSgrAndKeepsOneStylePerCharacter) {
  auto row = SplitStyledRow(kCodexGhostRow);
  EXPECT_EQ(row.plain, "\xE2\x80\xBA Explain this codebase");
  // 1 (›) + 1 (space) + 21 ("Explain this codebase")
  ASSERT_EQ(row.styles.size(), 23u);
  EXPECT_EQ(row.styles[0].attrs, kAttrBold);
  EXPECT_EQ(row.styles[1], CellStyle{});
  EXPECT_EQ(row.styles[2].attrs, kAttrDim);
}

TEST(TmuxStyle, AnUnstyledRowIsAllDefaultAndUnchanged) {
  auto row = SplitStyledRow("hello world");
  EXPECT_EQ(row.plain, "hello world");
  ASSERT_EQ(row.styles.size(), 11u);
  for (const auto& s : row.styles) EXPECT_EQ(s, CellStyle{});
}

TEST(TmuxStyle, ReadsIndexedAndTrueColorForegrounds) {
  auto indexed = SplitStyledRow("\x1b[38;5;6mA");
  auto truecolor = SplitStyledRow("\x1b[38;2;246;226;183mA");
  auto basic = SplitStyledRow("\x1b[31mA");
  EXPECT_NE(indexed.styles[0], CellStyle{});
  EXPECT_NE(truecolor.styles[0], CellStyle{});
  EXPECT_NE(basic.styles[0], CellStyle{});
  // Three different ways of saying "not the default colour" must not collide,
  // or a style change would read as "no change" and the ghost text would pass.
  EXPECT_NE(indexed.styles[0], truecolor.styles[0]);
  EXPECT_NE(indexed.styles[0], basic.styles[0]);
}

TEST(TmuxStyle, AttributeAndColourResetsReturnToTheDefault) {
  // A cell reached by "turn dim on, turn dim off" renders exactly like a cell
  // that was never touched; comparing raw escape state instead of decoded
  // state would call those two different and refuse for no reason.
  auto row = SplitStyledRow("\x1b[2ma\x1b[22mb\x1b[31mc\x1b[39md");
  ASSERT_EQ(row.styles.size(), 4u);
  EXPECT_EQ(row.styles[0].attrs, kAttrDim);
  EXPECT_EQ(row.styles[1], CellStyle{});
  EXPECT_NE(row.styles[2], CellStyle{});
  EXPECT_EQ(row.styles[3], CellStyle{});
}

TEST(TmuxStyle, StyleAtColumnCountsDisplayColumnsNotCharacters) {
  auto row = SplitStyledRow("\x1b[1m\xE4\xB8\xAD\x1b[0mab");  // 中(bold, 2 cells) a b
  EXPECT_EQ(StyleAtColumn(row.plain, row.styles, 0).attrs, kAttrBold);
  EXPECT_EQ(StyleAtColumn(row.plain, row.styles, 1).attrs, kAttrBold);  // 中's 2nd cell
  EXPECT_EQ(StyleAtColumn(row.plain, row.styles, 2), CellStyle{});
}

TEST(TmuxStyle, StyleAtColumnOutsideTheRowIsTheDefault) {
  auto row = SplitStyledRow("\x1b[2mab");
  EXPECT_EQ(StyleAtColumn(row.plain, row.styles, 9), CellStyle{});
  EXPECT_EQ(StyleAtColumn(row.plain, row.styles, -1), CellStyle{});
  // A snapshot carrying no style information at all (every hand-built one, and
  // any tmux that answered without escapes) must decode as "all default".
  EXPECT_EQ(StyleAtColumn("ab", {}, 0), CellStyle{});
}

TEST(TmuxParse, StripsEscapesFromRowsAndKeepsTheCaretRowStyles) {
  auto snap = ParseTmuxOutput("CLI|1\nFOC|1\nCUR|%0|2|1|80\nfirst\n" + kCodexGhostRow + "\n");
  ASSERT_TRUE(snap.has_value());
  ASSERT_EQ(snap->rows.size(), 2u);
  // Rows stay plain text, so every downstream slicing rule is unaffected.
  EXPECT_EQ(snap->rows[1], "\xE2\x80\xBA Explain this codebase");
  ASSERT_EQ(snap->caret_row_styles.size(), 23u);
  EXPECT_EQ(snap->caret_row_styles[2].attrs, kAttrDim);
  // The row above the caret is kept too: it is where `before` comes from when
  // the caret sits at column 0 of a wrapped line.
  ASSERT_EQ(snap->above_row_styles.size(), 5u);
}

TEST(TmuxContext, GhostTextRightOfTheCaretIsNotReportedAsAfter) {
  // The bug: codex draws a dim placeholder at the caret while the composer is
  // empty. capture-pane sees characters, so `after` became "E", NeedSpaceAfter
  // saw an ASCII letter, and every first CJK commit grew a trailing space.
  auto snap = ParseTmuxOutput("CLI|1\nFOC|1\nCUR|%0|2|0|80\n" + kCodexGhostRow + "\n");
  ASSERT_TRUE(snap.has_value());
  auto ctx = ExtractContext(*snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->after, "");
  // Only `after` is dropped. The left boundary is still read normally.
  EXPECT_EQ(ctx->before, " ");
}

TEST(TmuxContext, RealTextRightOfTheCaretIsStillReportedAsAfter) {
  // Same app, same prompt marker -- but the caret was moved back into text the
  // user actually typed, which renders in the same style as its neighbour.
  // Refusing here would be the regression: no more right-hand auto-spacing.
  auto snap = ParseTmuxOutput("CLI|1\nFOC|1\nCUR|%0|9|0|80\n" + kCodexTypedRow + "\n");
  ASSERT_TRUE(snap.has_value());
  ASSERT_EQ(snap->rows[0], "\xE2\x80\xBA  hello world");
  auto ctx = ExtractContext(*snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->after, "w");   // committing CJK here does want a space after
  EXPECT_EQ(ctx->before, " ");  // the caret sits between "hello" and "world"
}

TEST(TmuxContext, AGreyedRunAcrossTheCaretRefusesWithNoDimAnywhere) {
  // Not every ghost text is faint: zsh-autosuggestions defaults to `fg=8` and
  // fish to a 256-colour grey, which is SGR 90 here and carries no attribute.
  auto snap = ParseTmuxOutput("CLI|1\nFOC|1\nCUR|%0|2|0|80\ngi\x1b[90mt status\n");
  ASSERT_TRUE(snap.has_value());
  auto ctx = ExtractContext(*snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->after, "");
}

TEST(TmuxContext, SyntaxHighlightingUnderTheCaretIsStillTrusted) {
  // Measured from `vim -u NONE -c 'syntax on'` on this repo: the preprocessor
  // directive is 35 and the header name after it is 31. A hue boundary is not
  // evidence about whose text it is, and refusing here would cost a trailing
  // space in an editor for nothing.
  auto snap = ParseTmuxOutput(
      "CLI|1\nFOC|1\nCUR|%0|9|0|80\n\x1b[35m#include \x1b[31m<algorithm>\x1b[39m\n");
  ASSERT_TRUE(snap.has_value());
  ASSERT_EQ(snap->rows[0], "#include <algorithm>");
  auto ctx = ExtractContext(*snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, " ");
  EXPECT_EQ(ctx->after, "<");
}

TEST(TmuxStyle, MutedForegroundsAreTheGreysAndNothingElse) {
  EXPECT_TRUE(IsMutedColor(CellStyle::kBasic | 8));      // SGR 90, bright black
  EXPECT_TRUE(IsMutedColor(CellStyle::kIndexed | 8));    // 38;5;8
  EXPECT_TRUE(IsMutedColor(CellStyle::kIndexed | 240));  // greyscale ramp
  EXPECT_TRUE(IsMutedColor(CellStyle::kTrueColor | 0x808080u));
  EXPECT_FALSE(IsMutedColor(CellStyle::kDefault));
  EXPECT_FALSE(IsMutedColor(CellStyle::kBasic | 5));      // SGR 35, magenta
  EXPECT_FALSE(IsMutedColor(CellStyle::kIndexed | 130));  // 38;5;130, orange
  EXPECT_FALSE(IsMutedColor(CellStyle::kTrueColor | 0xF6E2B7u));
}

TEST(TmuxStyle, DeEmphasisIsRelativeToTheCellBesideIt) {
  CellStyle plain;
  CellStyle dim;
  dim.attrs = kAttrDim;
  CellStyle grey;
  grey.fg = CellStyle::kBasic | 8;
  CellStyle magenta;
  magenta.fg = CellStyle::kBasic | 5;

  EXPECT_TRUE(IsDeEmphasized(dim, plain));
  EXPECT_TRUE(IsDeEmphasized(grey, plain));
  EXPECT_FALSE(IsDeEmphasized(magenta, plain));
  EXPECT_FALSE(IsDeEmphasized(plain, dim));  // coming back OUT of a dim run
  EXPECT_FALSE(IsDeEmphasized(dim, dim));    // a wholly dim line is not ghosted
  EXPECT_FALSE(IsDeEmphasized(grey, grey));
}

TEST(TmuxContext, ASnapshotWithNoStyleInformationBehavesAsBefore) {
  // Hand-built snapshots (and any answer that carried no escapes) decode as
  // all-default, which is contiguous -- so this must not start refusing.
  Snapshot snap;
  snap.cursor_x = 2;
  snap.cursor_y = 0;
  snap.pane_width = 40;
  snap.rows = {
      "ab"
      "\xE4\xB8\xAD"};
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->after, "\xE4\xB8\xAD");
}

TEST(TmuxContext, CaretAtColumnZeroComparesAgainstTheWrappedRowAbove) {
  // `before` comes from the row above when the line wrapped, so the "cell to
  // the left" the styles are compared against has to come from there too.
  Snapshot snap;
  snap.cursor_x = 0;
  snap.cursor_y = 1;
  snap.pane_width = 4;
  snap.rows = {"abcd", "efgh"};
  snap.above_row_styles = std::vector<CellStyle>(4, CellStyle{});
  snap.caret_row_styles = std::vector<CellStyle>(4, CellStyle{});
  snap.caret_row_styles[0].attrs = kAttrDim;
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "d");
  EXPECT_EQ(ctx->after, "");
}

TEST(TmuxContext, CaretAtColumnZeroOfAFreshLineHasNoLeftNeighbourToTrust) {
  // No wrapped row above means nothing is adjacent to the caret on the left,
  // so there is no evidence that what is drawn to the right continues it --
  // which is exactly the shape of a composer placeholder starting at column 0.
  Snapshot snap;
  snap.cursor_x = 0;
  snap.cursor_y = 1;
  snap.pane_width = 40;
  snap.rows = {"abcd", "efgh"};
  auto ctx = ExtractContext(snap, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "");
  EXPECT_EQ(ctx->after, "");
}

TEST(TmuxArgs, AsksCapturePaneForEscapeSequences) {
  // Without -e the pane dump is characters only, and ghost text is
  // indistinguishable from the buffer.
  auto args = BuildTmuxArgs("");
  auto cp = std::find(args.begin(), args.end(), "capture-pane");
  ASSERT_NE(cp, args.end());
  EXPECT_NE(std::find(cp, args.end(), "-e"), args.end());
}

// A row longer than prefix_chars was cut by the config, not by the screen.
TEST(TmuxSourceUtil, TruncationByConfigWhenRowIsLongerThanAsked) {
  rime::tmux_detail::Snapshot snap;
  snap.pane_width = 80;
  snap.cursor_x = 16;  // 8 Han characters occupy 16 display columns
  snap.cursor_y = 0;
  snap.rows.push_back("今天天气真的很好");

  auto ctx = rime::tmux_detail::ExtractContext(snap, 4);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ("真的很好", ctx->before);
  EXPECT_EQ(4, ctx->before_depth);
  EXPECT_EQ(rime::Truncation::kByConfig, ctx->truncation);
}

// The row began before we ran out of budget: tmux simply cannot see further.
TEST(TmuxSourceUtil, TruncationByScreenWhenRowIsShorterThanAsked) {
  rime::tmux_detail::Snapshot snap;
  snap.pane_width = 80;
  snap.cursor_x = 4;
  snap.cursor_y = 0;
  snap.rows.push_back("今天天气真的很好");

  auto ctx = rime::tmux_detail::ExtractContext(snap, 64);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ("今天", ctx->before);
  EXPECT_EQ(2, ctx->before_depth);
  EXPECT_EQ(rime::Truncation::kByScreen, ctx->truncation);
}

// A region ending exactly on the budget is kByScreen for tmux, not kByConfig
// and not kFull: what ended it is the start of the row, which is a screen
// limit. kFull needs a visible start of the user's own text, which an
// unstyled row does not have -- see TmuxInputRegion below.
TEST(TmuxSourceUtil, TruncationExactFitIsByScreen) {
  rime::tmux_detail::Snapshot snap;
  snap.pane_width = 80;
  snap.cursor_x = 4;
  snap.cursor_y = 0;
  snap.rows.push_back("今天");

  auto ctx = rime::tmux_detail::ExtractContext(snap, 2);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ("今天", ctx->before);
  EXPECT_EQ(2, ctx->before_depth);
  EXPECT_EQ(rime::Truncation::kByScreen, ctx->truncation);
}

TEST(TmuxSourceUtil, AfterDepthCountsCharactersNotBytes) {
  rime::tmux_detail::Snapshot snap;
  snap.pane_width = 80;
  snap.cursor_x = 2;
  snap.cursor_y = 0;
  snap.rows.push_back("今天");

  auto ctx = rime::tmux_detail::ExtractContext(snap, 8);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ("天", ctx->after);
  EXPECT_EQ(1, ctx->after_depth);
}

TEST(TmuxParse, ReadsPaneCommand) {
  const std::string raw =
      "CLI|100\nFOC|on\nCUR|%7|3|1|80|claude\nprompt\ntyping here\n";
  auto snap = rime::tmux_detail::ParseTmuxOutput(raw);
  ASSERT_TRUE(snap.has_value());
  EXPECT_EQ(snap->pane_id, "%7");
  EXPECT_EQ(snap->pane_command, "claude");
}

TEST(TmuxParse, PaneCommandIsOptionalForOlderFormat) {
  const std::string raw = "CLI|100\nFOC|on\nCUR|%7|3|1|80\nprompt\n";
  auto snap = rime::tmux_detail::ParseTmuxOutput(raw);
  ASSERT_TRUE(snap.has_value());
  EXPECT_EQ(snap->pane_id, "%7");
  EXPECT_EQ(snap->pane_command, "");
}

TEST(TmuxParse, PaneCommandKeepsEmbeddedPipes) {
  // pane_current_command is the LAST field precisely so a command containing
  // '|' cannot shift the fields that follow it. Everything after the fifth
  // separator belongs to it.
  const std::string raw = "CLI|100\nFOC|on\nCUR|%7|3|1|80|sh -c a|b\nprompt\n";
  auto snap = rime::tmux_detail::ParseTmuxOutput(raw);
  ASSERT_TRUE(snap.has_value());
  EXPECT_EQ(snap->pane_command, "sh -c a|b");
}

TEST(TmuxArgs, AsksForPaneCurrentCommandLast) {
  auto args = rime::tmux_detail::BuildTmuxArgs("");
  bool found = false;
  for (const auto& a : args) {
    if (a.find("#{pane_current_command}") != std::string::npos) {
      found = true;
      EXPECT_NE(a.find("CUR|"), std::string::npos);
      EXPECT_EQ(a.substr(a.size() - std::string("|#{pane_current_command}").size()),
                "|#{pane_current_command}");
    }
  }
  EXPECT_TRUE(found);
}

// The socket path is what makes the two identity rungs agree on a key; see
// Snapshot::socket_path. Without it in the argv the polled rung is back to
// `copilot/tmux_source/socket`, which is empty on the default socket while
// the pushed rung reports an absolute path.
TEST(TmuxArgs, AsksForTheSocketPath) {
  auto args = rime::tmux_detail::BuildTmuxArgs("");
  bool found = false;
  for (const auto& a : args) {
    if (a == "SCK|#{socket_path}") found = true;
  }
  EXPECT_TRUE(found);
}

TEST(TmuxParse, ReadsSocketPath) {
  const std::string raw = "CLI|100\nFOC|on\nSCK|/tmp/tmux-501/work\nCUR|%7|3|1|80|claude\nprompt\n";
  auto snap = rime::tmux_detail::ParseTmuxOutput(raw);
  ASSERT_TRUE(snap.has_value());
  EXPECT_EQ(snap->socket_path, "/tmp/tmux-501/work");
  EXPECT_EQ(snap->pane_id, "%7");
  EXPECT_EQ(snap->pane_command, "claude");
}

TEST(TmuxParse, SocketPathIsOptional) {
  // A tmux too old to know `#{socket_path}` expands it to nothing; the whole
  // marker line may equally be absent. Either must parse, and leave the
  // caller to fall back to the configured socket.
  auto absent = rime::tmux_detail::ParseTmuxOutput("CLI|100\nFOC|on\nCUR|%7|3|1|80\nprompt\n");
  ASSERT_TRUE(absent.has_value());
  EXPECT_EQ(absent->socket_path, "");
  auto empty = rime::tmux_detail::ParseTmuxOutput("CLI|100\nFOC|on\nSCK|\nCUR|%7|3|1|80\nprompt\n");
  ASSERT_TRUE(empty.has_value());
  EXPECT_EQ(empty->socket_path, "");
}

TEST(TmuxParse, SocketPathKeepsEmbeddedPipes) {
  // Its own marker line exists so a path may hold the separator; everything
  // after "SCK|" is the path.
  const std::string raw = "CLI|100\nFOC|on\nSCK|/tmp/a|b/default\nCUR|%7|3|1|80|zsh\nprompt\n";
  auto snap = rime::tmux_detail::ParseTmuxOutput(raw);
  ASSERT_TRUE(snap.has_value());
  EXPECT_EQ(snap->socket_path, "/tmp/a|b/default");
}

// ---------------------------------------------------------------------------
// The input region: where the user's own text starts on the caret's row.
//
// The rows below are real `capture-pane -p -e` output, captured 2026-10-21 on
// the machine that reported the bug, with the typed text substituted in.
// Claude Code drew its prompt into the scoring context (`❯ 网络`), and the
// scorer -- which has never seen a prompt and reads `❯` as three byte-fallback
// tokens -- promoted 回复 over 恢复 at margin 1.11; with `网络` alone it
// prefers 恢复 by 1.56 nats.
// ---------------------------------------------------------------------------

namespace {

// Claude Code: `❯` and the no-break space after it are both grey (246); what
// the user types is drawn in the default colour.
const std::string kClaudeCodeRow =
    "\x1b[38;5;246m\xE2\x9D\xAF\xC2\xA0\x1b[39m"
    "\xE7\xBD\x91\xE7\xBB\x9C";  // 网络; caret at column 6
// codex: `›` is bold with no background; the composer -- the space after the
// marker included -- has a background colour.
const std::string kCodexComposerRow =
    "\x1b[1m\xE2\x80\xBA\x1b[0m\x1b[48;2;57;59;64m "
    "\xE7\xBD\x91\xE7\xBB\x9C";  // 网络; caret at column 6
// powerlevel10k, one line: the Apple and home icons are private-use glyphs, the
// first of them drawn before any SGR; `~` and `❯` are coloured, the typed text
// is not.
const std::string kP10kRow =
    "\xEF\x85\xB9 \x1b[38;5;31m\xEF\x80\x95 \x1b[1m\x1b[38;5;39m~\x1b[0m\x1b[38;5;31m "
    "\x1b[38;5;76m\xE2\x9D\xAF\x1b[39m "
    "\xE7\xBD\x91\xE7\xBB\x9C";  // 网络; caret at column 12

// `cursor_x` -1 puts the caret right after the row's last character.
std::optional<Context> ContextOf(const std::string& row, int cursor_x, int prefix_chars = 64) {
  if (cursor_x < 0) cursor_x = DisplayWidthOf(SplitStyledRow(row, false).plain);
  auto snap =
      ParseTmuxOutput("CLI|1\nFOC|1\nCUR|%0|" + std::to_string(cursor_x) + "|0|80\n" + row + "\n");
  if (!snap) return std::nullopt;
  return ExtractContext(*snap, prefix_chars);
}

}  // namespace

TEST(TmuxInputRegion, ClaudeCodePromptIsLeftOut) {
  auto ctx = ContextOf(kClaudeCodeRow, 6);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->before_depth, 2);
  // The start of the user's own text is what ended `before`, not the row.
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}

TEST(TmuxInputRegion, CodexMarkerIsLeftOutAndTheComposerBlankKept) {
  // The blank after `›` is drawn as part of the composer, so it is region.
  // It is deliberately not trimmed: a region of just " " must stay " ", or
  // AutoSpacer reads "" as "no screen evidence" and falls back to history.
  auto ctx = ContextOf(kCodexComposerRow, 6);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, " \xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}

TEST(TmuxInputRegion, PowerlevelPromptWithPathAndIconsIsLeftOut) {
  // The prompt holds letters (`~`, a path, a branch), so no rule about which
  // characters a prompt is made of could find its end. Its colour does.
  auto ctx = ContextOf(kP10kRow, 12);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, " \xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}

TEST(TmuxInputRegion, AnEmptyComposerKeepsTodaysAnswer) {
  // Caret right after Claude Code's prompt: the caret-left cell IS the prompt,
  // so the walk finds no boundary and reaches the row start. Nothing changes
  // for AutoSpacer, which sees the same trailing blank as before.
  auto ctx = ContextOf("\x1b[38;5;246m\xE2\x9D\xAF\xC2\xA0\x1b[39m", 2);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE2\x9D\xAF ");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kByScreen);
}

TEST(TmuxInputRegion, APromptDrawnLikeTheTextFallsToTheMarkerRule) {
  // PS1='$ ' with no colour: styles show no boundary, so the walk reaches the
  // row start and RowMarkerEnd decides instead (see TmuxRowMarker below).
  auto ctx = ContextOf("$ \xE7\xBD\x91\xE7\xBB\x9C", 6);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}

TEST(TmuxInputRegion, MultiColouredOwnTextShortensRatherThanCorrupts) {
  // zsh-syntax-highlighting colours the command name. The walk stops there and
  // loses `brew` -- the safe direction: fewer characters, none of them chrome.
  auto ctx = ContextOf("\x1b[32mbrew\x1b[39m update \xE7\xBD\x91\xE7\xBB\x9C", 16);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, " update \xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}

TEST(TmuxInputRegion, TheCharacterLeftOfTheCaretNeverChanges) {
  // AutoSpacer decides on the last character of `before`. Stripping only ever
  // removes from the left, so every spacing decision is unaffected.
  for (const auto& [row, col] : std::vector<std::pair<std::string, int>>{
           {kClaudeCodeRow, 6}, {kCodexComposerRow, 6}, {kP10kRow, 12}}) {
    auto ctx = ContextOf(row, col, 1);
    ASSERT_TRUE(ctx.has_value());
    EXPECT_EQ(ctx->before, "\xE7\xBB\x9C");
  }
}

TEST(TmuxInputRegion, ARegionLongerThanAskedIsCutByConfig) {
  auto ctx = ContextOf(kClaudeCodeRow, 6, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before_depth, 1);
  EXPECT_EQ(ctx->truncation, rime::Truncation::kByConfig);
}

TEST(TmuxInputRegion, AWrappedRowAboveIsWalkedWithItsOwnStyles) {
  // Caret at column 0 of a continuation row: `before` is the whole row above,
  // so the walk must read that row's styles, not the caret row's.
  Snapshot snap;
  snap.cursor_x = 0;
  snap.cursor_y = 1;
  snap.pane_width = 4;
  snap.rows = {"> ab", "cd"};
  snap.above_row_styles = std::vector<CellStyle>(4, CellStyle{});
  snap.above_row_styles[0].fg = CellStyle::kIndexed | 246;
  snap.above_row_styles[1].fg = CellStyle::kIndexed | 246;
  auto ctx = ExtractContext(snap, 64);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "ab");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}

// ---------------------------------------------------------------------------
// The fallback: a marker at the row start, when styles show no boundary.
//
// Measured on the same machine, same day: while Claude Code's composer is
// ACTIVE its `❯` is drawn in the default colour -- grey only while Claude is
// busy -- so the style walk finds nothing exactly when the user is typing.
// ---------------------------------------------------------------------------

namespace {

// Claude Code, composer active, as captured while typing 网络.
const std::string kClaudeCodeActiveRow =
    "\x1b[39m\xE2\x9D\xAF\xC2\xA0"
    "\xE7\xBD\x91\xE7\xBB\x9C";  // 网络; caret at column 6

}  // namespace

TEST(TmuxRowMarker, ActiveClaudeCodePromptIsLeftOut) {
  auto ctx = ContextOf(kClaudeCodeActiveRow, 6);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->before_depth, 2);
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}

TEST(TmuxRowMarker, AsciiPromptMarkersAreLeftOut) {
  for (const std::string marker : {"$", ">", "%", "#", "-", "->", "\xE2\x9E\x9C" /* ➜ */}) {
    auto ctx = ContextOf(marker + " \xE7\xBD\x91\xE7\xBB\x9C", -1);
    ASSERT_TRUE(ctx.has_value()) << marker;
    EXPECT_EQ(ctx->before, "\xE7\xBD\x91\xE7\xBB\x9C") << marker;
    EXPECT_EQ(ctx->truncation, rime::Truncation::kFull) << marker;
  }
}

TEST(TmuxRowMarker, AnUncolouredPowerlevelPromptIsLeftOutGroupByGroup) {
  // Icons are private-use, `~` is ASCII punctuation, `❯` a dingbat: three
  // marker groups, each followed by a blank.
  auto ctx = ContextOf("\xEF\x85\xB9 ~ \xE2\x9D\xAF \xE7\xBD\x91\xE7\xBB\x9C", -1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE7\xBD\x91\xE7\xBB\x9C");
}

TEST(TmuxRowMarker, AMarkerWithNothingAfterItIsKept) {
  // An empty composer. Stripping would leave "", which AutoSpacer reads as "no
  // screen evidence" and answers from history instead -- so the row stays.
  auto ctx = ContextOf("\x1b[39m\xE2\x9D\xAF\xC2\xA0", 2);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE2\x9D\xAF ");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kByScreen);
}

TEST(TmuxRowMarker, APromptWithLettersInItIsKept) {
  // Not a marker shape, so it leaks in exactly as before. Recorded rather than
  // fixed: telling `user@host %` from the user's own text needs more than the
  // row.
  auto ctx = ContextOf("me@mac % \xE7\xBD\x91\xE7\xBB\x9C", -1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "me@mac % \xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kByScreen);
}

TEST(TmuxRowMarker, TextThatStartsTheRowIsKept) {
  for (const std::string row : {"\xE7\xBD\x91\xE7\xBB\x9C \xE6\x81\xA2\xE5\xA4\x8D",  // 网络 恢复
                                "1. \xE7\xBD\x91\xE7\xBB\x9C",              // a numbered list
                                "\xE2\x80\x94\xE7\xBD\x91\xE7\xBB\x9C"}) {  // —网络, no blank
    auto ctx = ContextOf(row, -1);
    ASSERT_TRUE(ctx.has_value()) << row;
    EXPECT_EQ(ctx->before, row) << row;
  }
}

TEST(TmuxRowMarker, FourMarkerCharactersAreNotAPrompt) {
  auto ctx = ContextOf("---- \xE7\xBD\x91\xE7\xBB\x9C", -1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "---- \xE7\xBD\x91\xE7\xBB\x9C");
}

TEST(TmuxRowMarker, AContinuationRowHasNoPromptToStrip) {
  // The row above fills the pane, so the caret row continues a wrapped line:
  // its first cell is the middle of the user's text, not a prompt.
  Snapshot snap;
  snap.cursor_x = 4;
  snap.cursor_y = 1;
  snap.pane_width = 4;
  snap.rows = {"abcd", "- xy"};
  auto ctx = ExtractContext(snap, 64);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "- xy");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kByScreen);
}

TEST(TmuxRowMarker, TheCharacterLeftOfTheCaretNeverChanges) {
  auto ctx = ContextOf(kClaudeCodeActiveRow, 6, 1);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE7\xBB\x9C");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kByConfig);
}

TEST(TmuxRowMarker, AFullWidthRuleAboveIsABorderNotAWrap) {
  // Claude Code draws a pane-wide `────` directly above its composer. It fills
  // the row exactly, as wrapped text would, but holds no text at all -- and
  // reading it as a wrap is what kept `❯ 网络` in the scorer's context after
  // the marker rule shipped (live, 2026-10-21 16:06).
  Snapshot snap;
  snap.cursor_x = 6;
  snap.cursor_y = 1;
  snap.pane_width = 6;
  snap.rows = {
      "\xE2\x94\x80\xE2\x94\x80\xE2\x94\x80\xE2\x94\x80\xE2\x94\x80\xE2\x94\x80",  // ──────
      "\xE2\x9D\xAF\xC2\xA0\xE7\xBD\x91\xE7\xBB\x9C"};                             // ❯ 网络
  auto ctx = ExtractContext(snap, 64);
  ASSERT_TRUE(ctx.has_value());
  EXPECT_EQ(ctx->before, "\xE7\xBD\x91\xE7\xBB\x9C");
  EXPECT_EQ(ctx->truncation, rime::Truncation::kFull);
}
