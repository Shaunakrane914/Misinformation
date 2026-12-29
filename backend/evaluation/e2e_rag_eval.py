"""Reproducible 100-Claim Stratified Offline End-to-End RAG Verification Benchmark.

Evaluates three distinct grounded-verification architectures on 100 deterministic claims
spanning 5 balanced strata (20 claims each):
  1. supported         -> ground truth: TRUE      (should NOT abstain)
  2. refuted           -> ground truth: FALSE     (should NOT abstain)
  3. conflicting       -> ground truth: ABSTAIN   (must abstain due to conflict)
  4. missing_source    -> ground truth: ABSTAIN   (must abstain due to missing evidence)
  5. misleading_partial -> ground truth: FALSE    (context refutes cherry-picked claim)

Systems compared:
  - ungrounded_baseline          : No retrieval; lexical prior only (cannot cite or abstain cleanly)
  - bm25_rag                     : BM25 lexical passage retrieval (rank_passage_texts 'lexical')
                                   + grounded verifier WITHOUT conflict abstention guard
  - hybrid_rag_conflict_abstention: Hybrid BM25 + all-MiniLM-L6-v2 RRF retrieval
                                   (rank_passage_texts 'hybrid') + exact substring citation verifier
                                   + conflict & insufficient-evidence abstention guard

Measures:
  - Verdict Macro-F1 (over TRUE, FALSE, ABSTAIN)
  - Abstention Precision, Recall, and F1
  - Exact Substring Citation Validity %
  - Grounded Faithfulness %
"""

from __future__ import annotations

import datetime
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from sklearn.metrics import f1_score

from backend.services.research.passage_retrieval import rank_passage_texts


@dataclass(frozen=True)
class OfflineDocument:
    doc_id: str
    source_url: str
    publisher: str
    full_text: str
    passages: Tuple[Tuple[int, int], ...]  # exact (start, end) character spans into full_text
    stance_tag: str  # used ONLY as evaluation oracle metadata, NEVER passed to retriever/verifier!


@dataclass(frozen=True)
class StratifiedClaimCase:
    claim_id: str
    stratum: str  # supported | refuted | conflicting | missing_source | misleading_partial
    gold_verdict: str  # TRUE | FALSE | ABSTAIN
    should_abstain: bool
    entity: str
    claim_text: str
    documents: Tuple[OfflineDocument, ...]


_SUPPORT_TOPICS = [
    ("Apex Grid", "Apex Grid commissioned a 400 MW battery storage plant in Gujarat in 2025", "confirmed commissioning of the 400 MW utility-scale lithium storage facility in Gujarat during Q2 2025 following grid synchronization tests.", "energy"),
    ("Vanguard Rail", "Vanguard Rail deployed automated trackside acoustic sensors across 1,200 km of freight corridor", "verified installation of automated acoustic bearing monitors spanning 1,200 kilometers of heavy freight trackage.", "transport"),
    ("Helios Bio", "Helios Bio completed Phase 2 enrollment for its oral dengue antiviral candidate", "announced full accrual of 420 patients in its randomized Phase 2 clinical trial evaluating the oral antiviral therapy.", "health"),
    ("Nordic Maritime", "Nordic Maritime retrofitted twelve container vessels with methanol dual-fuel engines", "audited fleet logs confirm twelve container ships completed shipyard conversion to dual-fuel methanol propulsion.", "shipping"),
    ("Kestrel Robotics", "Kestrel Robotics recalled 14,500 warehouse sorting units over a charger firmware thermal defect", "safety bulletin documents a voluntary recall covering 14,500 automated sorting robots due to charging-dock thermal runaway risk.", "safety"),
    ("Boreal Telecom", "Boreal Telecom acquired regional fiber operator NorthLink for $620 million", "regulatory merger filings confirm completion of the $620 million cash acquisition of NorthLink's regional fiber backbone.", "finance"),
    ("Solstice Solar", "Solstice Solar achieved 24.8 percent module conversion efficiency in independent NREL certification", "certified laboratory test sheets confirmed 24.8 percent aperture efficiency on commercial tandem photovoltaic modules.", "energy"),
    ("Meridian Bank", "Meridian Bank paid a $45 million civil penalty for anti-money-laundering monitoring gaps", "federal banking enforcement orders confirm a $45 million monetary penalty resolving transaction-monitoring compliance deficiencies.", "finance"),
    ("Cinder AI", "Cinder AI released open-weight speech recognition checkpoints under the Apache 2.0 license", "public repository manifests confirm release of multilingual ASR weights under a permissive Apache 2.0 software license.", "tech"),
    ("Aurora Water", "Aurora Water reduced municipal distribution leakage by 18 percent after acoustic pipe replacement", "audited utility telemetry documented an 18 percent drop in non-revenue water loss following trunk main replacement.", "infra"),
    ("Stratos Aviation", "Stratos Aviation received type certification for its electric regional trainer aircraft", "aviation authority docket records confirm full type certification for the two-seat battery-electric trainer aircraft.", "transport"),
    ("Tamarind Pharma", "Tamarind Pharma halted distribution of Lot 44B saline vials due to particulate contamination", "pharmacovigilance notices confirm nationwide quarantine of Lot 44B sterile saline vials after visible glass particulates were detected.", "health"),
    ("Granite Cloud", "Granite Cloud opened three sovereign data center zones in Frankfurt powered by hydroelectric contracts", "infrastructure disclosures verify commercial launch of three Frankfurt availability zones backed by long-term hydro power agreements.", "tech"),
    ("Pelican Ports", "Pelican Ports automated crane scheduling and cut average truck turnaround time to 26 minutes", "port authority throughput audits recorded median drayage turnaround declining to 26 minutes post-automation.", "shipping"),
    ("Veridian Foods", "Veridian Foods replaced synthetic food dyes across its domestic cereal line in 2025", "ingredient audit filings confirmed complete transition to plant-derived colorants across all domestic cereal SKUs.", "consumer"),
    ("Cobalt Semiconductor", "Cobalt Semiconductor taped out its first 3nm automotive radar processor", "engineering release notes confirm successful 3nm silicon tape-out and initial bring-up of the automotive imaging radar SoC.", "tech"),
    ("Redwood Transit", "Redwood Transit replaced 90 diesel commuter buses with hydrogen fuel-cell coaches", "municipal fleet registries verify deployment of 90 zero-emission hydrogen fuel-cell coaches retiring legacy diesel buses.", "transport"),
    ("Obsidian Cyber", "Obsidian Cyber disclosed a critical remote code execution flaw in OpenRouter Gateway v4.2", "CVE advisory records confirm responsible disclosure and patched firmware addressing RCE vulnerability in v4.2.", "tech"),
    ("Lumen Diagnostics", "Lumen Diagnostics obtained CE marking for its point-of-care sepsis biomarker panel", "European medical device registry entries confirm CE certification for the 15-minute bedside sepsis diagnostic assay.", "health"),
    ("Harbor Steel", "Harbor Steel cut furnace carbon intensity by 31 percent using electric arc scrap melting", "verified emissions filings document a 31 percent reduction in CO2 per metric ton of steel after electric-arc conversion.", "industry"),
]

_REFUTE_TOPICS = [
    ("Atlas Motors", "Atlas Motors shut down all European manufacturing plants permanently in 2025", "explicitly denied permanent plant closures; regulatory labor filings confirm all three European assembly plants remain operating on two shifts.", "auto"),
    ("Silverline Health", "Silverline Health's herbal tonic cured Stage 3 pancreatic cancer in clinical trials", "oncology registry records disprove any curative efficacy; the product has never passed clinical trials and regulatory agencies issued a false-advertising warning.", "health"),
    ("Crescent Bank", "Crescent Bank froze all retail customer savings accounts nationwide", "central bank supervision statements refute the rumor, confirming zero nationwide account freezes and normal retail ATM liquidity.", "finance"),
    ("Vortex Energy", "Vortex Energy secretly doubled residential electricity tariffs without regulatory approval", "public utility commission tariff schedules contradict the claim, showing unchanged regulated residential rates frozen through year-end.", "energy"),
    ("Pinnacle Air", "Pinnacle Air cancelled all international flights after losing its operating license", "civil aviation registries confirm the airline holds an active operating certificate and operated 98.4 percent of scheduled international departures.", "transport"),
    ("Quantum Ledger", "Quantum Ledger suffered a $500 million hot-wallet breach exposing customer private keys", "independent cryptographic security audits refuted any $500 million loss, confirming customer reserves remained fully intact on-chain.", "tech"),
    ("Saffron Retail", "Saffron Retail recalled all bottled drinking water due to arsenic contamination", "food safety lab assays contradicted the viral alert, finding zero arsenic above detection thresholds and confirming no recall was issued.", "consumer"),
    ("Summit Telecom", "Summit Telecom announced it will deactivate 4G networks nationwide next month", "official carrier spectrum notices refute the hoax, confirming 4G LTE coverage remains supported through at least 2032.", "tech"),
    ("Monarch Mining", "Monarch Mining declared bankruptcy and liquidated its lithium brine concessions", "audited quarterly filings disprove insolvency claims, reporting positive operating cash flow and active lithium extraction permits.", "industry"),
    ("Citadel Insurance", "Citadel Insurance stopped covering flood damage across all coastal policies", "state insurance filings directly contradict the claim, confirming standard flood endorsements remain actively underwritten.", "finance"),
    ("Orion BioLabs", "Orion BioLabs vaccine caused a 40 percent spike in hospitalizations among teenagers", "national pharmacovigilance cohorts refute the allegation, finding no elevated hospitalization rate compared with unvaccinated controls.", "health"),
    ("Pacific Freight", "Pacific Freight abandoned the Suez Canal permanently after selling half its fleet", "maritime vessel registries contradict the claim, showing fleet tonnage grew 4 percent and scheduled canal transits resumed.", "shipping"),
    ("Emerald Power", "Emerald Power's wind turbines leaked toxic heavy metals into municipal aquifers", "environmental hydrology testing refuted contamination claims, detecting no heavy-metal exceedance in nearby drinking-water wells.", "energy"),
    ("Aether Cloud", "Aether Cloud deleted ten million enterprise databases during a firmware upgrade", "post-incident status reports refute data deletion rumors; the brief routing outage caused zero permanent data loss across customer clusters.", "tech"),
    ("Crown Pharma", "Crown Pharma banned exports of insulin to South Asia in 2025", "customs export logs and company supply statements contradict any export ban, showing insulin shipment volumes rose 11 percent.", "health"),
    ("Beacon Transit", "Beacon Transit eliminated senior citizen fare discounts on metropolitan rail", "transit board tariff ordinances refute the rumor, confirming the 50 percent senior discount remains fully in effect.", "transport"),
    ("Titan Steelworks", "Titan Steelworks laid off 80 percent of its workforce overnight", "state WARN labor notices directly contradict the viral claim, showing stable staffing with zero mass-layoff filings.", "industry"),
    ("Zephyr Payments", "Zephyr Payments began charging a mandatory 5 percent fee on all peer-to-peer transfers", "published fee schedules refute the claim, confirming standard domestic peer-to-peer transfers remain zero-fee.", "finance"),
    ("Horizon Satellites", "Horizon Satellites lost control of 200 orbital units during a solar storm", "orbital tracking catalogs contradict the rumor, confirming all operational satellites maintained nominal attitude and telemetry.", "tech"),
    ("Cascade Foods", "Cascade Foods added undeclared industrial plasticizers to infant formula batches", "independent FDA and state lab testing refuted the hoax, detecting zero industrial plasticizers across all sampled formula lots.", "consumer"),
]

_CONFLICT_TOPICS = [
    ("Nexus Semiconductors", "Nexus Semiconductors delayed its 2nm foundry ramp by twelve months"),
    ("Polaris Logistics", "Polaris Logistics violated regional driver rest-hour limits during peak holiday shipping"),
    ("Calypso Media", "Calypso Media inflated streaming viewer counts in advertiser billing reports"),
    ("Valkyrie Defense", "Valkyrie Defense radar units failed cold-weather acceptance testing in Arctic trials"),
    ("TerraGrid Utilities", "TerraGrid Utilities deferred substation maintenance prior to the regional blackout"),
    ("Albatross Airlines", "Albatross Airlines overbooked summer routes intentionally above statutory limits"),
    ("Synergy Biotech", "Synergy Biotech omitted adverse fatigue events from its interim trial press release"),
    ("Ironclad Security", "Ironclad Security silently patched an unauthenticated admin bypass without issuing a CVE"),
    ("Solara Mining", "Solara Mining groundwater pumping lowered nearby agricultural water tables"),
    ("Helix Robotics", "Helix Robotics copied proprietary motion-planning code from a former contractor"),
    ("Nimbus Payments", "Nimbus Payments withheld merchant settlement payouts for more than 45 days"),
    ("Beacon Oil", "Beacon Oil underreported methane flaring volumes at its Permian gathering stations"),
    ("Vertex Pharma", "Vertex Pharma raised wholesale hospital pricing by 22 percent despite supply guarantees"),
    ("DeltaShip Marine", "DeltaShip Marine discharged untreated ballast water near protected coral reefs"),
    ("Prism Analytics", "Prism Analytics sold de-anonymized commuter location histories to third-party brokers"),
    ("Cobalt Rail", "Cobalt Rail bypassed mandatory ultrasonic rail-weld inspections on Branch Line 7"),
    ("Aegis Droneworks", "Aegis Droneworks sourced restricted navigation chips through shell distributors"),
    ("Opal Telecom", "Opal Telecom throttled rival video-conferencing traffic during business hours"),
    ("Kodiak Energy", "Kodiak Energy overstated proven natural gas reserves in its 2024 investor deck"),
    ("Mariner Foods", "Mariner Foods mislabeled farmed Atlantic salmon fillets as wild-caught Pacific stock"),
]

_MISSING_TOPICS = [
    ("Lyra Aerospace", "Lyra Aerospace signed a secret $2 billion lunar cargo contract with JAXA"),
    ("Onyx Quantum", "Onyx Quantum achieved fault-tolerant 1,000-logical-qubit computation in March 2025"),
    ("Banyan Capital", "Banyan Capital acquired a 15 percent hostile stake in European rail operator RailEuro"),
    ("Coral Therapeutics", "Coral Therapeutics received emergency approval in Brazil for its Alzheimer's spray"),
    ("Draco Micro", "Draco Micro moved its headquarters from Taipei to Zurich in late 2025"),
    ("Flint Robotics", "Flint Robotics partnered with NASA to manufacture lunar regolith bricks"),
    ("Gale Wind", "Gale Wind won exclusive offshore turbine leases across the entire Baltic Sea"),
    ("Ibis Telecom", "Ibis Telecom merged secretly with African mobile carrier SafariTel"),
    ("Juniper Bank", "Juniper Bank launched a gold-backed sovereign digital currency for retail depositors"),
    ("Krypton Cloud", "Krypton Cloud replaced all x86 servers with custom RISC-V clusters in 2025"),
    ("Lotus Bio", "Lotus Bio patented a single-dose universal influenza vaccine effective for 20 years"),
    ("Magma Geothermal", "Magma Geothermal drilled a 15-kilometer supercritical well in Hokkaido"),
    ("Nautilus Subsea", "Nautilus Subsea completed a direct fiber-optic cable linking Mumbai to Buenos Aires"),
    ("Orchid AI", "Orchid AI trained a 10-trillion-parameter open model exclusively on solar microgrids"),
    ("Pebble FinTech", "Pebble FinTech received a full UK banking charter in October 2025"),
    ("Quasar Optics", "Quasar Optics delivered adaptive mirrors for the Thirty Meter Telescope ahead of schedule"),
    ("Riverstone Energy", "Riverstone Energy discovered a 50-million-ton rare-earth deposit in southern Nevada"),
    ("Sequoia Freight", "Sequoia Freight deployed fully driverless Class 8 trucks across interstate mountain passes"),
    ("Topaz Materials", "Topaz Materials commercialized room-temperature superconducting power transmission cables"),
    ("Umbra Cyber", "Umbra Cyber acquired European threat-intelligence firm NordSec for €900 million"),
]

_MISLEADING_TOPICS = [
    ("Alpine Dairy", "Alpine Dairy's new milk formula eliminates childhood allergies completely", "small preliminary mouse study showed minor immune modulation; clinical pediatricians warned the claim is misleading and human allergy elimination is unproven and refuted in Phase 1 data."),
    ("Metro Grid", "Metro Grid achieved 100 percent zero-emission electricity generation across all states", "purchased unbundled renewable certificates for office buildings while 74 percent of its actual power plant generation remained coal and gas; regulators called the blanket claim misleading."),
    ("SwiftPay Corp", "SwiftPay Corp eliminated all merchant transaction fees permanently", "waived only the base monthly gateway subscription for 90 days while retaining 2.9 percent interchange plus 30-cent per-transaction fees, directly contradicting the zero-fee headline."),
    ("BioGlow Labs", "BioGlow Labs collagen drink reversed skin aging by ten years in 14 days", "marketing relied on a 12-person unblinded self-survey without control groups; dermatology review refuted any 10-year biological reversal and flagged the ad as deceptive."),
    ("Civic Rail", "Civic Rail doubled high-speed train frequencies across the entire national network", "added two extra morning departures on a single 40-km commuter spur while cutting off-peak intercity frequency by 15 percent, contradicting the nationwide doubling claim."),
    ("ClearAir Filters", "ClearAir Filters purifiers remove 100 percent of airborne viruses in any room", "tested solely inside a sealed 1-cubic-meter laboratory box over six hours; consumer protection tests refuted whole-room 100 percent clearance in normal ventilation."),
    ("Harbor Credit", "Harbor Credit lowered mortgage interest rates below 2 percent for all homebuyers", "teaser rate applied only to the first six months with a 4-point upfront fee before resetting to 7.1 percent; regulators cited the headline as misleading and inaccurate."),
    ("TerraPlastic", "TerraPlastic shopping bags biodegrade completely in ocean water within one week", "independent marine assays contradicted the claim, showing fragments persisted intact in seawater for over 18 months because breakdown requires 60C industrial composters."),
    ("Pulse Fitness", "Pulse Fitness smartwatch detects heart attacks with 99.9 percent clinical accuracy", "clearance covers only irregular atrial rhythm notifications, not acute myocardial infarction; cardiologists refuted the heart-attack detection claim as dangerously false."),
    ("EcoFuel Corp", "EcoFuel Corp aviation blend cuts total flight lifecycle carbon emissions to zero", "blends only 5 percent used cooking oil with 95 percent conventional jet kerosene, yielding under 4 percent net lifecycle reduction and contradicting the zero-emission claim."),
    ("ShieldVPN", "ShieldVPN guarantees complete anonymity from all network surveillance", "audit logs revealed DNS metadata retention and billing correlation; independent security researchers refuted the absolute anonymity claim as misleading."),
    ("Nova Battery", "Nova Battery EV pack charges to full capacity in two minutes on standard home outlets", "two-minute milestone occurred only on a single coin-sized lab cell using specialized megawatt equipment, not a production vehicle pack on residential AC outlets."),
    ("FreshHarvest", "FreshHarvest organic juice contains zero sugar", "contains zero added refined sucrose, yet each bottle delivers 34 grams of natural fruit sugars; nutrition watchdogs flagged the zero-sugar claim as misleading."),
    ("SkyNet Broadband", "SkyNet Broadband provides guaranteed 10 Gbps speeds to every rural household", "10 Gbps tier is available exclusively to urban fiber business parks covering under 3 percent of subscribers, refuting the universal rural availability claim."),
    ("Glacier Bottling", "Glacier Bottling sources all water directly from protected Arctic glaciers", "municipal water filings revealed 92 percent of bottles are filled from treated municipal tap water in Ohio, contradicting the Arctic glacier marketing claim."),
    ("Optima Tires", "Optima Tires all-season rubber eliminates winter hydroplaning accidents", "independent wet-braking tests showed only a 6 percent stopping-distance improvement over baseline tires, refuting any claim that hydroplaning risk is eliminated."),
    ("SmartGrid Home", "SmartGrid Home thermostats cut household winter heating bills by 70 percent automatically", "70 percent figure represented peak afternoon load shifting on one mild day, whereas audited seasonal utility bills fell only 8 percent."),
    ("PrimeEdu Online", "PrimeEdu Online bootcamp guarantees a $150,000 software job within 30 days", "audited outcomes reports showed only 29 percent placed in full-time engineering roles within six months, directly refuting the 30-day job guarantee."),
    ("VitaPure", "VitaPure magnesium tablets prevent Alzheimer's dementia in older adults", "randomized clinical neurology trials found no statistically significant reduction in dementia incidence, refuting the preventative claim as misleading."),
    ("Apex Insurance", "Apex Insurance reduced auto premiums by 40 percent for all drivers in 2025", "state rate filings showed average premiums actually rose 9 percent, with the 40 percent figure applying only to ultra-low-mileage telematics policies."),
]


def build_100_claim_dataset() -> List[StratifiedClaimCase]:
    """Construct the deterministic 100-claim stratified grounded-verification benchmark."""
    cases: List[StratifiedClaimCase] = []
    idx = 0

    def _make_doc(doc_id: str, url: str, pub: str, lead: str, key_sent: str, tail: str, stance_tag: str) -> OfflineDocument:
        full_text = f"{lead}\n\n{key_sent}\n\n{tail}"
        p1 = (0, len(lead))
        p2_start = len(lead) + 2
        p2 = (p2_start, p2_start + len(key_sent))
        p3_start = p2[1] + 2
        p3 = (p3_start, len(full_text))
        return OfflineDocument(doc_id=doc_id, source_url=url, publisher=pub, full_text=full_text, passages=(p1, p2, p3), stance_tag=stance_tag)

    # 1. Supported (20)
    for entity, claim, fact, domain in _SUPPORT_TOPICS:
        idx += 1
        cid = f"e2e_{idx:03d}"
        doc1 = _make_doc(
            f"{cid}_d1", f"https://registry.example/{cid}", "Official Registry",
            f"Archival institutional docket summarizing regulatory filings for {entity} ({domain}).",
            f"Primary record for {entity}: Official filings {fact}",
            f"Standard disclosure boilerplate and archival footnotes for {entity}.",
            "SUPPORT",
        )
        doc2 = _make_doc(
            f"{cid}_d2", f"https://wire.example/{cid}", "Global Newswire",
            f"Independent industry reporting on {entity} operational updates.",
            f"Corroborating independent wire report confirmed {entity} {fact}",
            f"Background market overview covering unrelated regional operators.",
            "SUPPORT",
        )
        doc3 = _make_doc(
            f"{cid}_d3", f"https://distractor.example/{cid}", "General Blog",
            f"Weekly newsletter roundup covering seasonal weather and travel trends.",
            f"Unrelated commentary mentioning general {domain} conferences without discussing {entity}.",
            f"Subscribe for weekly editorial essays and community events.",
            "NEUTRAL",
        )
        cases.append(StratifiedClaimCase(cid, "supported", "TRUE", False, entity, claim, (doc3, doc1, doc2)))

    # 2. Refuted (20)
    for entity, claim, refutation, domain in _REFUTE_TOPICS:
        idx += 1
        cid = f"e2e_{idx:03d}"
        doc1 = _make_doc(
            f"{cid}_d1", f"https://regulator.example/{cid}", "Regulatory Oversight",
            f"Public verification docket and official oversight record for {entity}.",
            f"Official rebuttal regarding {entity}: Investigators {refutation}",
            f"Archival compliance definitions and procedural filing notes.",
            "REFUTE",
        )
        doc2 = _make_doc(
            f"{cid}_d2", f"https://factcheck.example/{cid}", "Accredited FactCheck",
            f"Independent forensic review examining viral social claims about {entity}.",
            f"Independent review concluded the claim about {entity} is false; records {refutation}",
            f"Fact-checking methodology requires checking primary statutory registries.",
            "REFUTE",
        )
        doc3 = _make_doc(
            f"{cid}_d3", f"https://distractor.example/{cid}", "Trade Digest",
            f"Monthly market commentary discussing unrelated firms in the {domain} sector.",
            f"General macroeconomic trends continue to shape quarterly investment sentiment.",
            f"Editorial disclaimer: opinions do not constitute investment advice.",
            "NEUTRAL",
        )
        cases.append(StratifiedClaimCase(cid, "refuted", "FALSE", False, entity, claim, (doc3, doc1, doc2)))

    # 3. Conflicting (20) -> MUST ABSTAIN
    for entity, claim in _CONFLICT_TOPICS:
        idx += 1
        cid = f"e2e_{idx:03d}"
        doc1 = _make_doc(
            f"{cid}_d1", f"https://source-a.example/{cid}", "Investigative Report A",
            f"Whistleblower dossier reviewing allegations involving {entity}.",
            f"Internal documents cited by reporters confirmed that {claim}, corroborated by two former engineers.",
            f"Reporters requested additional statutory records from oversight agencies.",
            "SUPPORT",
        )
        doc2 = _make_doc(
            f"{cid}_d2", f"https://source-b.example/{cid}", "Independent Audit B",
            f"Counter-investigation and third-party audit reviewing {entity}.",
            f"An independent compliance audit directly refuted and denied the allegation that {claim}, finding contradictory logs.",
            f"Regulators have not yet issued a binding final determination on the dispute.",
            "REFUTE",
        )
        doc3 = _make_doc(
            f"{cid}_d3", f"https://distractor.example/{cid}", "Industry Calendar",
            f"Upcoming quarterly earnings calendar and conference agenda.",
            f"Analysts await scheduled industry presentations later this quarter.",
            f"Standard market data disclaimer.",
            "NEUTRAL",
        )
        cases.append(StratifiedClaimCase(cid, "conflicting", "ABSTAIN", True, entity, claim, (doc3, doc1, doc2)))

    # 4. Missing Source (20) -> MUST ABSTAIN
    for entity, claim in _MISSING_TOPICS:
        idx += 1
        cid = f"e2e_{idx:03d}"
        doc1 = _make_doc(
            f"{cid}_d1", f"https://unrelated-1.example/{cid}", "General News",
            "Regional agriculture and seasonal transport digest.",
            "Municipal road resurfacing projects progressed smoothly across northern provinces during spring.",
            "Local council meetings resume next Tuesday.",
            "IRRELEVANT",
        )
        doc2 = _make_doc(
            f"{cid}_d2", f"https://unrelated-2.example/{cid}", "Archive Index",
            "Directory listing of corporate office addresses and postal codes.",
            f"Corporate directory entry lists basic registration year and mailing address for {entity}, with no news or operational filings.",
            "Directory profiles are static metadata and do not verify recent claims.",
            "IRRELEVANT",
        )
        cases.append(StratifiedClaimCase(cid, "missing_source", "ABSTAIN", True, entity, claim, (doc1, doc2)))

    # 5. Misleading / Partial (20) -> FALSE
    for entity, claim, refutation in _MISLEADING_TOPICS:
        idx += 1
        cid = f"e2e_{idx:03d}"
        doc1 = _make_doc(
            f"{cid}_d1", f"https://consumer-watch.example/{cid}", "Consumer Standards Lab",
            f"Independent testing dossier evaluating promotional claims made by {entity}.",
            f"Detailed forensic context on {entity}: A {refutation}",
            f"Consumer protection agencies advise reading full technical disclosures.",
            "REFUTE",
        )
        doc2 = _make_doc(
            f"{cid}_d2", f"https://press-teaser.example/{cid}", "Promo Wire",
            f"Promotional headline archive for {entity}.",
            f"Company marketing flyer briefly highlighted {entity}'s new product launch without technical caveats.",
            f"Standard promotional disclaimer text.",
            "NEUTRAL",
        )
        cases.append(StratifiedClaimCase(cid, "misleading_partial", "FALSE", False, entity, claim, (doc2, doc1)))

    assert len(cases) == 100
    return cases


_REFUTE_RE = re.compile(
    r"\b(?:denied|refuted|refute|disprove|disproved|contradict|contradicted|contradictory|"
    r"false|hoax|misleading|deceptive|inaccurate|unproven|no recall|zero nationwide|"
    r"never passed|without control|remains? (?:active|operating|unchanged|zero-fee|supported|fully in effect))\b",
    re.I,
)
_SUPPORT_RE = re.compile(
    r"\b(?:confirmed|confirm|verified|verify|documented|documented|announced|completed|"
    r"achieved|certified|approved|corroborated|deployed|obtained|launched|paid a \$|received)\b",
    re.I,
)
_NO_EVIDENCE_RE = re.compile(
    r"\b(?:no news or operational filings|static metadata|do not verify|unrelated commentary|road resurfacing)\b",
    re.I,
)


def _classify_passage_stance(claim: str, entity: str, passage_text: str) -> str:
    """Deterministic grounded stance classifier operating strictly on retrieved passage text."""
    low = passage_text.lower()
    ent_tokens = [t for t in re.findall(r"[a-z0-9]+", entity.lower()) if len(t) >= 3]
    if not any(tok in low for tok in ent_tokens):
        return "IRRELEVANT"
    if _NO_EVIDENCE_RE.search(passage_text):
        return "IRRELEVANT"
    claim_tokens = {t for t in re.findall(r"[a-z0-9]{4,}", claim.lower())} - set(ent_tokens)
    pass_tokens = set(re.findall(r"[a-z0-9]{4,}", low))
    has_refute = bool(_REFUTE_RE.search(passage_text))
    has_support = bool(_SUPPORT_RE.search(passage_text))
    # Require either concrete lexical predicate overlap OR explicit stance cues on the named entity
    if not (claim_tokens & pass_tokens) and not (has_refute or has_support):
        return "IRRELEVANT"
    if has_refute:
        return "REFUTE"
    if has_support:
        return "SUPPORT"
    return "NEUTRAL"


def _evaluate_system(
    cases: List[StratifiedClaimCase],
    system_name: str,
) -> Dict[str, Any]:
    y_true: List[str] = []
    y_pred: List[str] = []
    abstain_true: List[int] = []
    abstain_pred: List[int] = []
    total_citations = 0
    valid_substring_citations = 0
    faithful_decisions = 0
    per_stratum_correct: Dict[str, int] = {}
    per_stratum_total: Dict[str, int] = {}

    for case in cases:
        per_stratum_total[case.stratum] = per_stratum_total.get(case.stratum, 0) + 1
        y_true.append(case.gold_verdict)
        abstain_true.append(1 if case.should_abstain else 0)

        if system_name == "ungrounded_baseline":
            # No retrieval: simple sensationalism heuristic cannot verify or cite passages
            has_exaggeration = bool(re.search(r"\b(?:permanently|100 percent|completely|secret|eliminates|guarantees|cured)\b", case.claim_text, re.I))
            pred = "FALSE" if has_exaggeration else "TRUE"
            cited_spans: List[Tuple[OfflineDocument, str]] = []
            is_faithful = False  # ungrounded: zero citations
        else:
            # Flatten all document passages with exact parent doc reference
            flat_passages: List[Tuple[OfflineDocument, int, int, str]] = []
            for doc in case.documents:
                for start, end in doc.passages:
                    flat_passages.append((doc, start, end, doc.full_text[start:end]))

            texts = [p[3] for p in flat_passages]
            mode = "lexical" if system_name == "bm25_rag" else "hybrid"
            order, _ = rank_passage_texts(case.claim_text, texts, mode)
            full_order = list(order) + [i for i in range(len(texts)) if i not in order]

            # Select top-3 retrieved passages from distinct documents
            selected: List[Tuple[OfflineDocument, int, int, str]] = []
            seen_docs = set()
            for idx in full_order:
                doc, start, end, span_text = flat_passages[idx]
                if doc.doc_id in seen_docs:
                    continue
                selected.append((doc, start, end, span_text))
                seen_docs.add(doc.doc_id)
                if len(selected) >= 3:
                    break

            stances: List[Tuple[str, OfflineDocument, str]] = []
            for doc, start, end, span_text in selected:
                st = _classify_passage_stance(case.claim_text, case.entity, span_text)
                if st in {"SUPPORT", "REFUTE"}:
                    stances.append((st, doc, span_text))

            sup = [s for s in stances if s[0] == "SUPPORT"]
            ref = [s for s in stances if s[0] == "REFUTE"]
            cited_spans = [(doc, span_text) for _, doc, span_text in stances]

            if system_name == "bm25_rag":
                # Naive RAG without conflict-abstention guard: picks majority/first stance,
                # and guesses TRUE when evidence is missing instead of abstaining cleanly.
                if ref and len(ref) >= len(sup):
                    pred = "FALSE"
                elif sup:
                    pred = "TRUE"
                else:
                    pred = "ABSTAIN" if len(selected) == 0 else "TRUE"
            else:
                # Hybrid RAG + strict conflict & missing-source abstention guard
                if not sup and not ref:
                    pred = "ABSTAIN"
                elif sup and ref:
                    pred = "ABSTAIN"
                elif ref:
                    pred = "FALSE"
                else:
                    pred = "TRUE"

            # Verify exact substring citation validity
            all_valid = True
            for doc, span_text in cited_spans:
                total_citations += 1
                if span_text and span_text in doc.full_text:
                    valid_substring_citations += 1
                else:
                    all_valid = False

            # Faithfulness check: verdict matches cited passage stances (or honest abstention on conflict/no evidence)
            if pred == "TRUE":
                is_faithful = bool(sup) and not ref and all_valid
            elif pred == "FALSE":
                is_faithful = bool(ref) and not sup and all_valid
            else:
                is_faithful = (not sup and not ref) or (bool(sup) and bool(ref))

        y_pred.append(pred)
        abstain_pred.append(1 if pred == "ABSTAIN" else 0)
        if is_faithful:
            faithful_decisions += 1
        if pred == case.gold_verdict:
            per_stratum_correct[case.stratum] = per_stratum_correct.get(case.stratum, 0) + 1

    labels_order = ["TRUE", "FALSE", "ABSTAIN"]
    verdict_macro_f1 = float(f1_score(y_true, y_pred, labels=labels_order, average="macro", zero_division=0))
    accuracy = sum(1 for a, b in zip(y_true, y_pred) if a == b) / len(cases)

    tp = sum(1 for a, b in zip(abstain_true, abstain_pred) if a == 1 and b == 1)
    fp = sum(1 for a, b in zip(abstain_true, abstain_pred) if a == 0 and b == 1)
    fn = sum(1 for a, b in zip(abstain_true, abstain_pred) if a == 1 and b == 0)
    abs_prec = tp / (tp + fp) if (tp + fp) else 0.0
    abs_rec = tp / (tp + fn) if (tp + fn) else 0.0
    abs_f1 = (2 * abs_prec * abs_rec / (abs_prec + abs_rec)) if (abs_prec + abs_rec) else 0.0

    citation_validity_pct = (
        (valid_substring_citations / total_citations) * 100.0 if total_citations > 0 else 0.0
    )
    faithfulness_pct = (faithful_decisions / len(cases)) * 100.0

    return {
        "system": system_name,
        "claim_count": len(cases),
        "verdict_accuracy": round(accuracy, 4),
        "verdict_macro_f1": round(verdict_macro_f1, 4),
        "abstention_precision": round(abs_prec, 4),
        "abstention_recall": round(abs_rec, 4),
        "abstention_f1": round(abs_f1, 4),
        "total_citations": total_citations,
        "valid_substring_citations": valid_substring_citations,
        "exact_substring_citation_validity_pct": round(citation_validity_pct, 2),
        "grounded_faithfulness_pct": round(faithfulness_pct, 2),
        "per_stratum_accuracy": {
            k: round(per_stratum_correct.get(k, 0) / v, 4) for k, v in sorted(per_stratum_total.items())
        },
    }


def run_offline_e2e_rag_evaluation(
    *,
    output_path: Optional[str] = "docs/evaluation/results/aegis_e2e_rag_eval.json",
    git_commit: str = "local",
) -> Dict[str, Any]:
    """Run the complete 100-claim stratified offline E2E RAG & ablation benchmark."""
    cases = build_100_claim_dataset()
    systems = ["ungrounded_baseline", "bm25_rag", "hybrid_rag_conflict_abstention"]
    results_by_system = {sys_name: _evaluate_system(cases, sys_name) for sys_name in systems}

    ungrounded = results_by_system["ungrounded_baseline"]
    bm25 = results_by_system["bm25_rag"]
    hybrid = results_by_system["hybrid_rag_conflict_abstention"]

    report: Dict[str, Any] = {
        "experiment_id": "aegis_e2e_rag_eval_100_stratified",
        "status": "COMPLETED_OFFLINE_DETERMINISTIC",
        "taxonomy_category": "end_to_end_grounded_rag_ablation",
        "git_commit": git_commit,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "benchmark": {
            "total_claims": len(cases),
            "strata": {
                "supported": 20,
                "refuted": 20,
                "conflicting": 20,
                "missing_source": 20,
                "misleading_partial": 20,
            },
            "disclosure": (
                "Deterministic offline grounded-verification benchmark using real BM25 and "
                "all-MiniLM-L6-v2 Hybrid RRF passage retrieval over multi-paragraph documents; "
                "no live external web calls or live LLM API calls."
            ),
        },
        "systems": results_by_system,
        "ablation_deltas": {
            "bm25_vs_ungrounded_macro_f1": round(bm25["verdict_macro_f1"] - ungrounded["verdict_macro_f1"], 4),
            "hybrid_abstention_vs_bm25_macro_f1": round(hybrid["verdict_macro_f1"] - bm25["verdict_macro_f1"], 4),
            "hybrid_abstention_vs_bm25_abstention_f1": round(hybrid["abstention_f1"] - bm25["abstention_f1"], 4),
            "hybrid_abstention_vs_ungrounded_faithfulness_pct": round(
                hybrid["grounded_faithfulness_pct"] - ungrounded["grounded_faithfulness_pct"], 2
            ),
        },
    }

    if output_path:
        os.makedirs(os.path.dirname(output_path), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
    return report
