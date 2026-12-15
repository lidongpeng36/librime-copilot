#include <gtest/gtest.h>

#include "rerank_llm.h"

using namespace rime::llm_rerank;
using rime::LlmRerankOptions;

namespace {

LlmRerankOptions Opts() {
  LlmRerankOptions o;
  o.top_n = 4;
  o.margin = 2.0f;
  o.length_exponent = 0.7f;
  return o;
}

}  // namespace

TEST(IsAllHan, AcceptsHanRejectsEverythingElse) {
  EXPECT_TRUE(IsAllHan("故意"));
  EXPECT_TRUE(IsAllHan("的"));
  EXPECT_FALSE(IsAllHan("guyide"));  // the raw input candidate
  EXPECT_FALSE(IsAllHan("故意de"));  // mixed
  EXPECT_FALSE(IsAllHan("，"));      // CJK punctuation is not Han
  EXPECT_FALSE(IsAllHan(""));
}

// The incumbent is the first ALL-HAN candidate, never cands[0]. 39.6% of real
// segments have the raw input at 0 because RawInputFilter puts it there on
// purpose; comparing against it would make the model fight that policy.
TEST(Decide, IncumbentIsTheFirstHanCandidateNotIndexZero) {
  std::vector<std::string> cands{"guyide", "顾忌", "故意"};
  std::vector<float> lp{-1.0f, -20.0f, -1.0f};
  std::vector<int> nt{3, 2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.incumbent_index, 1);
  EXPECT_EQ(d.promote_index, 2);
}

TEST(Decide, NeverPromotesANonHanCandidate) {
  // The raw input scores best; it must still not be chosen.
  std::vector<std::string> cands{"顾忌", "guyide"};
  std::vector<float> lp{-20.0f, -0.1f};
  std::vector<int> nt{2, 3};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kMargin);
}

TEST(Decide, DeclinesWhenNoHanCandidateExists) {
  std::vector<std::string> cands{"guyide", "abc"};
  std::vector<float> lp{-1.0f, -2.0f};
  std::vector<int> nt{3, 1};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kNoHan);
}

TEST(Decide, DeclinesBelowTheMargin) {
  std::vector<std::string> cands{"顾忌", "故意"};
  std::vector<float> lp{-10.0f, -11.0f};  // challenger is worse
  std::vector<int> nt{2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kMargin);
}

// score = logprob / n_tokens^0.7, NOT the mean. Measured: the mean nets
// +12.0%, the 0.7 exponent nets +13.1%, the raw sum +9.2%.
TEST(Decide, UsesTheLengthExponentNotTheMean) {
  // Two candidates, equal raw logprob, different lengths. Under the mean the
  // longer one wins by a factor of 3; under ^0.7 by 3^0.7 ~= 2.16. Pick
  // numbers where the two rules disagree about crossing the margin.
  std::vector<std::string> cands{"的", "故意的"};
  std::vector<float> lp{-6.0f, -6.0f};
  std::vector<int> nt{1, 3};
  auto d = Decide(cands, lp, nt, Opts());
  // -6/1^0.7 = -6.0 ; -6/3^0.7 = -2.78 ; margin = 3.22 >= 2.0
  EXPECT_EQ(d.promote_index, 1);
  EXPECT_NEAR(d.margin, 3.22f, 0.05f);
}

TEST(Decide, ScoresAtMostTopN) {
  // The gold sits at index 5, outside top_n=4, so it is never considered.
  std::vector<std::string> cands{"顾忌", "估计", "故一", "古意", "孤意", "故意"};
  std::vector<float> lp{-20.0f, -20.0f, -20.0f, -20.0f, -20.0f, -0.1f};
  std::vector<int> nt{2, 2, 2, 2, 2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.n_scored, 4);
  EXPECT_EQ(d.promote_index, -1);
}

TEST(Decide, PromotingTheIncumbentItselfIsNotAPromotion) {
  std::vector<std::string> cands{"故意", "顾忌"};
  std::vector<float> lp{-0.1f, -20.0f};
  std::vector<int> nt{2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kMargin);
}

// The enum and the wire format must not drift. Telemetry serializes these
// exact strings (schema v2); a mapping defined in the telemetry header would
// let someone add an enumerator without a string.
TEST(SkipReasonName, CoversEveryEnumerator) {
  EXPECT_STREQ(SkipReasonName(SkipReason::kNone), "none");
  EXPECT_STREQ(SkipReasonName(SkipReason::kDisabled), "disabled");
  EXPECT_STREQ(SkipReasonName(SkipReason::kBattery), "battery");
  EXPECT_STREQ(SkipReasonName(SkipReason::kNoModel), "nomodel");
  EXPECT_STREQ(SkipReasonName(SkipReason::kNoContext), "noctx");
  EXPECT_STREQ(SkipReasonName(SkipReason::kCold), "cold");
  EXPECT_STREQ(SkipReasonName(SkipReason::kNoHan), "nohan");
  EXPECT_STREQ(SkipReasonName(SkipReason::kMargin), "margin");
}

TEST(Decide, HandlesEmptyInput) {
  auto d = Decide({}, {}, {}, Opts());
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kNoHan);
  EXPECT_EQ(d.n_scored, 0);
}

// Decide is a public pure function; a caller passing mismatched parallel
// vectors must get a truncated decision, not an out-of-bounds read. ASAN in
// CI would catch the read, but only on the day it happens.
TEST(Decide, TruncatesToTheShortestParallelVector) {
  std::vector<std::string> cands{"顾忌", "故意", "估计"};
  std::vector<float> lp{-20.0f, -0.1f, -0.1f};
  std::vector<int> nt{2};  // deliberately short
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.n_scored, 1);
  EXPECT_EQ(d.incumbent_index, 0);
  EXPECT_EQ(d.promote_index, -1);
}

// `best` is what the model preferred, whether or not it cleared the margin.
// Without it a decline records how far short something fell but not what it
// was, and "the model agreed with the head" cannot be told apart from "the
// threshold blocked the model's pick" -- two findings whose fixes are
// opposite (lower the margin vs. retrain).
TEST(Decide, BestIndexIsSetWhenTheMarginBlocksThePromotion) {
  std::vector<std::string> cands{"哪里", "那里"};
  std::vector<float> lp{-4.0f, -3.5f};  // 那里 scores better, but not by 2.0
  std::vector<int> nt{2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kMargin);
  EXPECT_EQ(d.best_index, 1);
  EXPECT_EQ(d.incumbent_index, 0);
}

// margin == 0.0 means the head IS the model's pick. Reading that as "lost by
// a hair" is the misreading this field exists to prevent.
TEST(Decide, BestIndexIsTheIncumbentWhenTheModelAgreesWithTheHead) {
  std::vector<std::string> cands{"阅读", "月度"};
  std::vector<float> lp{-2.0f, -9.0f};
  std::vector<int> nt{2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.skip, SkipReason::kMargin);
  EXPECT_EQ(d.best_index, d.incumbent_index);
  EXPECT_FLOAT_EQ(d.margin, 0.0f);
}

TEST(Decide, BestIndexStaysUnsetWithNoHanCandidate) {
  std::vector<std::string> cands{"nali", "ww"};
  std::vector<float> lp{-1.0f, -1.0f};
  std::vector<int> nt{2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.skip, SkipReason::kNoHan);
  EXPECT_EQ(d.best_index, -1);
}

TEST(Decide, BestIndexEqualsPromoteIndexOnAPromotion) {
  std::vector<std::string> cands{"guyide", "顾忌", "故意"};
  std::vector<float> lp{-1.0f, -20.0f, -1.0f};
  std::vector<int> nt{3, 2, 2};
  auto d = Decide(cands, lp, nt, Opts());
  EXPECT_EQ(d.promote_index, 2);
  EXPECT_EQ(d.best_index, 2);
}

// kNone means "the model ran". The db-context gate ends the segment before
// anything is scored, so kNone must never survive it: StatsAccumulator counts
// such a trace in llm_acted and pushes its us=0 into the latency samples,
// and telemetry_commit turns it into an `llm` object whose skip is "" --
// three untrue numbers from one value.
TEST(SkipForEmptyDbContext, ReplacesKNoneWithNoContext) {
  EXPECT_EQ(SkipForEmptyDbContext(SkipReason::kNone), SkipReason::kNoContext);
}

// A reason the fallback chain already established is the more specific truth
// and must survive: "the battery gate stopped this" is not "no context".
TEST(SkipForEmptyDbContext, KeepsAnyReasonTheChainAlreadyEstablished) {
  EXPECT_EQ(SkipForEmptyDbContext(SkipReason::kBattery), SkipReason::kBattery);
  EXPECT_EQ(SkipForEmptyDbContext(SkipReason::kCold), SkipReason::kCold);
  EXPECT_EQ(SkipForEmptyDbContext(SkipReason::kNoModel), SkipReason::kNoModel);
  EXPECT_EQ(SkipForEmptyDbContext(SkipReason::kDisabled), SkipReason::kDisabled);
}

// The db-context gate itself, extracted from CopilotRerankFilter::Apply so it
// can be driven without a Rime engine (the same move ComputeSpaceCommitText
// made). `db_context_empty` is "the trailing Han run is empty", which is the
// only thing the db can key on and is a condition the MODEL does not share --
// it reads punctuation and Latin perfectly well.
TEST(BailOnEmptyDbContext, NeverBailsWhenTheDbHasAContext) {
  for (bool eligible : {true, false}) {
    for (bool require : {true, false}) {
      EXPECT_FALSE(BailOnEmptyDbContext(/*db_context_empty=*/false, eligible, require));
    }
  }
}

// Today's behaviour, and the default: an empty db context ends the segment
// whatever the model could have done with it.
TEST(BailOnEmptyDbContext, RequiringHanContextBailsEvenWhenTheModelIsReady) {
  EXPECT_TRUE(BailOnEmptyDbContext(/*db_context_empty=*/true, /*llm_eligible=*/true,
                                   /*require_han_context=*/true));
}

// The switch off: the model is allowed into the segments the db cannot key on.
TEST(BailOnEmptyDbContext, LiftedGateLetsAnEligibleModelThrough) {
  EXPECT_FALSE(BailOnEmptyDbContext(/*db_context_empty=*/true, /*llm_eligible=*/true,
                                    /*require_han_context=*/false));
}

// Lifting the gate must NOT keep a segment alive that neither path can act on.
// With no db context and no eligible model there is nothing left to do, and
// falling through would reach LookupContinuations("") -- a db query on an empty
// key, for a caller that has already been told the answer is nothing.
TEST(BailOnEmptyDbContext, LiftedGateStillBailsWithNoEligibleModel) {
  EXPECT_TRUE(BailOnEmptyDbContext(/*db_context_empty=*/true, /*llm_eligible=*/false,
                                   /*require_han_context=*/false));
}

TEST(ContextGate, SeparatesUnavailableEmptyAndNonHanWithoutChangingFallbackOrder) {
  EXPECT_STREQ(ContextGate(false, true, true, true), "unavailable");
  EXPECT_STREQ(ContextGate(true, true, true, true), "empty");
  EXPECT_STREQ(ContextGate(true, false, true, true), "non_han");
  EXPECT_STREQ(ContextGate(true, false, true, false), "clear");
  EXPECT_STREQ(ContextGate(true, false, false, true), "clear");
  EXPECT_STREQ(SkipReasonName(SkipReason::kNoSource), "nosource");
  EXPECT_EQ(SkipForEmptyDbContext(SkipReason::kCold), SkipReason::kCold);
}

// The prior is added AFTER length normalisation. Added before, it would be
// divided by n^0.7 and the measured behaviour (spec section 4) would change.
// This case promotes if the prior is (wrongly) added to raw_logprob.
TEST(DecideWithPriors, PriorIsAddedAfterLengthNormalisation) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"甲", "乙丙"};
  std::vector<float> lp{-5.0f, -8.0f};
  std::vector<int> nt{1, 4};  // 乙丙: -8 / 4^0.7 = -3.03 -> margin 1.97 unprimed
  std::vector<float> priors{0.0f, -1.5f};
  auto d = Decide(cands, lp, nt, priors, o);
  // after: -3.03 - 1.5 = -4.53 -> margin 0.47 < 1 -> declined
  // before (wrong): (-8 - 1.5) / 2.639 = -3.60 -> margin 1.40 -> promoted
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kMargin);
}

TEST(DecideWithPriors, EmptyPriorsIsTodaysDecisionExactly) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"guyide", "顾忌", "故意", "固意"};
  std::vector<float> lp{-1.0f, -9.0f, -3.0f, -6.0f};
  std::vector<int> nt{3, 2, 2, 2};
  const auto a = Decide(cands, lp, nt, o);
  const auto b = Decide(cands, lp, nt, std::vector<float>{}, o);
  EXPECT_EQ(a.promote_index, b.promote_index);
  EXPECT_EQ(a.best_index, b.best_index);
  EXPECT_EQ(a.incumbent_index, b.incumbent_index);
  EXPECT_EQ(a.skip, b.skip);
  EXPECT_EQ(a.n_scored, b.n_scored);
  EXPECT_FLOAT_EQ(a.margin, b.margin);
  EXPECT_FLOAT_EQ(b.prior_delta, 0.0f);
  EXPECT_FALSE(b.prior_changed_verdict);
}

// 先 -> 现, the measured worst pair: the prior on the word head blocks it.
TEST(DecideWithPriors, APriorThatBlocksAPromotionIsFlaggedAndDated) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"先", "现"};
  std::vector<float> lp{-3.0f, -1.0f};  // unprimed margin 2.0 -> promotes 现
  std::vector<int> nt{1, 1};
  std::vector<float> priors{-0.04f, -3.73f};
  auto d = Decide(cands, lp, nt, priors, o);
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.best_index, 0);  // the model, with the prior, now agrees with the head
  EXPECT_TRUE(d.prior_changed_verdict);
  // margin - prior_delta recovers the unprimed margin, whatever `best` became.
  EXPECT_NEAR(d.margin - d.prior_delta, 2.0f, 1e-5f);
  // What the prior blocked: without it, 现 would have been promoted. `best`
  // is the post-prior pick, so this is the only record of the challenger.
  EXPECT_EQ(d.promote_index_noprior, 1);
}

// 可 -> 课, the measured worst created pair. The model alone keeps 可 (margin
// 0.5 < 1); the prior penalises 可 as a word head and lifts the margin over the
// threshold. Measured 2026-10-09 -> 12-15: promotions the prior created out of
// nothing were accepted 24 times and rejected 53. So by default the prior may
// only block or redirect a promotion, never create one.
TEST(DecideWithPriors, APriorMayNotCreateAPromotionByDefault) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"可", "课"};
  std::vector<float> lp{-2.0f, -1.5f};  // unprimed margin 0.5 -> declined
  std::vector<int> nt{1, 1};
  std::vector<float> priors{-1.2f, -0.05f};  // primed margin 1.65 -> would promote
  auto d = Decide(cands, lp, nt, priors, o);
  EXPECT_EQ(d.promote_index, -1);
  EXPECT_EQ(d.skip, SkipReason::kMargin);
  EXPECT_TRUE(d.prior_vetoed);
  // The vetoed challenger is still named, so telemetry can score the veto.
  EXPECT_EQ(d.best_index, 1);
  // The verdict is the no-prior one, so the prior changed nothing.
  EXPECT_FALSE(d.prior_changed_verdict);
  EXPECT_EQ(d.promote_index_noprior, -1);
}

TEST(DecideWithPriors, WordHeadCreateRestoresTheV10Decision) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  o.word_head_create = true;
  std::vector<std::string> cands{"可", "课"};
  std::vector<float> lp{-2.0f, -1.5f};
  std::vector<int> nt{1, 1};
  std::vector<float> priors{-1.2f, -0.05f};
  auto d = Decide(cands, lp, nt, priors, o);
  EXPECT_EQ(d.promote_index, 1);
  EXPECT_FALSE(d.prior_vetoed);
  EXPECT_TRUE(d.prior_changed_verdict);
}

// Redirecting is kept: when the model alone promotes 乙, and the prior moves the
// pick to 丙, the prior's pick wins (37 accepted against 11 for the no-prior
// pick, same window).
TEST(DecideWithPriors, APriorMayStillRedirectAPromotion) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"甲", "乙", "丙"};
  std::vector<float> lp{-4.0f, -1.0f, -1.5f};
  std::vector<int> nt{1, 1, 1};
  std::vector<float> priors{0.0f, -2.0f, 0.0f};
  auto d = Decide(cands, lp, nt, priors, o);
  EXPECT_EQ(d.promote_index, 2);
  EXPECT_EQ(d.promote_index_noprior, 1);
  EXPECT_FALSE(d.prior_vetoed);
  EXPECT_TRUE(d.prior_changed_verdict);
}

TEST(DecideWithPriors, NoPriorsNeverVetoes) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"先", "现"};
  std::vector<float> lp{-3.0f, -1.0f};
  std::vector<int> nt{1, 1};
  auto d = Decide(cands, lp, nt, std::vector<float>{}, o);
  EXPECT_EQ(d.promote_index, 1);
  EXPECT_FALSE(d.prior_vetoed);
}

TEST(DecideWithPriors, WithoutPriorsTheNoPriorPromotionIsUnset) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"先", "现"};
  std::vector<float> lp{-3.0f, -1.0f};
  std::vector<int> nt{1, 1};
  auto d = Decide(cands, lp, nt, std::vector<float>{}, o);
  EXPECT_EQ(d.promote_index, 1);
  EXPECT_EQ(d.promote_index_noprior, -1);
}

TEST(DecideWithPriors, AllZeroPriorsChangeNothing) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"先", "现"};
  std::vector<float> lp{-3.0f, -1.0f};
  std::vector<int> nt{1, 1};
  auto d = Decide(cands, lp, nt, std::vector<float>{0.0f, 0.0f}, o);
  EXPECT_EQ(d.promote_index, 1);
  EXPECT_FALSE(d.prior_changed_verdict);
  EXPECT_FLOAT_EQ(d.prior_delta, 0.0f);
}

TEST(DecideWithPriors, AShortPriorsVectorReadsMissingEntriesAsZero) {
  LlmRerankOptions o = Opts();
  o.margin = 1.0f;
  std::vector<std::string> cands{"先", "现", "线"};
  std::vector<float> lp{-3.0f, -1.0f, -9.0f};
  std::vector<int> nt{1, 1, 1};
  auto d = Decide(cands, lp, nt, std::vector<float>{-0.1f}, o);  // only 先 has one
  EXPECT_EQ(d.promote_index, 1);
  EXPECT_FALSE(d.prior_changed_verdict);
}
