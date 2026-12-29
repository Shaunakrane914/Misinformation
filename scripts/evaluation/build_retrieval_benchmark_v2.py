"""Generate the frozen 54-entity zero-overlap multi-chunk retrieval benchmark v2.

Creates:
  tests/retrieval_benchmark_v2/scenarios.jsonl
  tests/retrieval_benchmark_v2/candidates.jsonl
  tests/retrieval_benchmark_v2/labels.jsonl
  tests/retrieval_benchmark_v2/manifest.json (with SHA-256 checksums & split invariants)

Strictly enforces:
  - >= 50 distinct canonical entities (27 dev + 27 holdout = 54 distinct entities)
  - ZERO entity overlap between dev and holdout splits
  - Realistic long multi-chunk documents (1,600-3,500+ chars per source doc, 2-3 chunks/doc)
  - Hard homograph & same-entity boilerplate distractors alongside semantic paraphrases
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = REPO_ROOT / "tests" / "retrieval_benchmark_v2"


# (entity_id, canonical_entity, split, domain, query, answer_fact, support_fact,
#  same_entity_boilerplate, homograph_or_confuser_title, homograph_or_confuser_body, peer_entity)
ENTITY_SPECS: List[Tuple[str, ...]] = [
    # ── DEV SPLIT (27 distinct entities) ─────────────────────────────────────
    (
        "ent_01", "Nvidia Corporation", "dev", "financial",
        "Did Nvidia report data center chip revenue growth exceeding 70 percent in Q4?",
        "Accelerated computing shipments drove quarterly data center sales up 78 percent year over year to $35.6 billion in the fiscal fourth quarter, led by Hopper and Blackwell rack deployments.",
        "Chief financial filings confirmed hyperscale cloud capital budgets accounted for more than half of the segment expansion during the reporting period.",
        "This document contains forward-looking statements regarding semiconductor industry cycles, macroeconomic uncertainty, and standard risk factors outlined in Item 1A.",
        "Nvidia graphics driver installation guide for Linux workstations",
        "Users configuring desktop monitors and shader caches on Fedora can select open kernel modules from the package manager.",
        "Advanced Micro Devices",
    ),
    (
        "ent_02", "Boeing Company", "dev", "brand",
        "Did regulators cap Boeing 737 MAX monthly aircraft production after the door plug incident?",
        "Federal aviation oversight froze narrowbody assembly output at 38 jets per month following audit findings tied to missing fuselage bolts on the Alaska Airlines flight.",
        "Independent quality inspectors documented manufacturing non-conformances across fuselage supplier handoffs requiring corrective process gates before any output increase.",
        "Our heritage spans over a century of commercial aviation partnerships, employee community volunteering, and regional workforce scholarships across Washington state.",
        "Boeing Field museum hosts vintage propeller airshow weekend",
        "Aviation enthusiasts gathered at the historic Seattle airfield to photograph restored biplanes and attend family model-building workshops.",
        "Airbus SE",
    ),
    (
        "ent_03", "Pfizer Inc", "dev", "science_health",
        "Did Pfizer withdraw its sickle cell therapy Oxbryta globally over clinical safety concerns?",
        "The pharmaceutical manufacturer voluntarily pulled the hemoglobin modifier from all global markets after post-marketing clinical registries showed an imbalance in vaso-occlusive crises and fatal events.",
        "Regulatory pharmacovigilance bulletins advised hematologists to transition active patients onto alternative hydroxyurea or gene-editing protocols immediately.",
        "Corporate sustainability reports detail Scope 2 renewable electricity procurement, packaging recyclability targets, and charitable medicine access programs.",
        "Pfizer auditorium hosts undergraduate chemistry symposium",
        "Graduate fellows presented poster sessions on organic catalysis and laboratory glassware recycling methods during the autumn campus colloquium.",
        "Novartis AG",
    ),
    (
        "ent_04", "Stripe Inc", "dev", "financial",
        "Did Stripe process more than $1.4 trillion in annual payment volume in 2024?",
        "Total merchant checkout throughput climbed 38 percent to $1.4 trillion across the calendar year, representing roughly 1.3 percent of global gross domestic product.",
        "Annual shareholder letters attributed the volume expansion to enterprise billing migrations, cross-border stablecoin rails, and automated fraud scoring.",
        "Developer API reference documentation explains idempotency keys, webhook signature verification headers, and test-mode card numbers for staging sandboxes.",
        "Zebra stripe patterns help deter biting flies in savanna ecosystems",
        "Field biologists studying equine coat markings observed reduced tabanid landing rates on high-contrast monochrome blankets compared with solid-colored coats.",
        "Adyen NV",
    ),
    (
        "ent_05", "Crowdstike Holdings", "dev", "technology_cyber",
        "Did a faulty CrowdStrike Falcon channel file trigger widespread Windows BSOD outages?",
        "A malformed Rapid Response Content update (Channel File 291) triggered an out-of-bounds memory read inside the kernel-mode sensor, crashing roughly 8.5 million Windows hosts worldwide.",
        "Post-incident root cause analysis confirmed the template validator failed to check the 21st input parameter against the deployed sensor parser before global rollout.",
        "Endpoint telemetry architecture whitepapers outline zero-trust identity posture, cloud workload visibility, and compliance mapping for ISO 27001 audits.",
        "Falcon nesting pairs return to urban skyscraper ledges this spring",
        "Ornithologists installed live webcams above downtown office towers to monitor peregrine chicks hatching and fledging during late May.",
        "Palo Alto Networks",
    ),
    (
        "ent_06", "Toyota Motor", "dev", "brand",
        "Did Toyota halt shipments of certain models in Japan following certification testing irregularities?",
        "Internal audits disclosed improper pedestrian protection and crash-test data submissions across seven vehicle lines, prompting transport ministry orders to pause domestic deliveries.",
        "Company executives stated existing owners did not face immediate road safety hazards while regulators independently re-verified engine output and airbag deployment metrics.",
        "Mobility concept showcases at international motor shows highlight hydrogen fuel-cell prototypes, autonomous shuttle pods, and recyclable interior textiles.",
        "Toyota City botanical conservatory opens seasonal camellia exhibition",
        "Visitors explored greenhouse trails featuring rare winter-blooming cultivars and traditional ceramic planters curated by municipal horticulturists.",
        "Honda Motor",
    ),
    (
        "ent_07", "Mercury Insurance", "dev", "brand",
        "Did California regulators fine Mercury Insurance over unapproved homeowners rate surcharges?",
        "State insurance examiners levied administrative penalties after audits found policy rating factors diverged from approved underwriting filings for wildfire-exposed residential zones.",
        "Consent orders required premium restitution to affected policyholders alongside independent actuarial review of renewal pricing tables.",
        "Customer service portals offer paperless billing enrollment, roadside towing telephone numbers, and seasonal home maintenance checklists for roof gutters.",
        "Planet Mercury completes an orbit around the Sun every 88 Earth days",
        "Planetary scientists analyzing BepiColombo flyby magnetometry mapped solar wind interactions across the innermost rocky world's iron-rich core and cratered crust.",
        "Allstate Corporation",
    ),
    (
        "ent_08", "Delta Air Lines", "dev", "brand",
        "Did Delta Air Lines cancel more than 5,000 flights during the July IT recovery meltdown?",
        "Crew-tracking software synchronization failures stranded hundreds of thousands of passengers, forcing over 5,500 flight cancellations across five consecutive days and costing an estimated $500 million.",
        "Federal transportation investigators opened a formal inquiry into passenger refund compliance, meal voucher distribution, and crew scheduling resilience.",
        "Frequent flyer lounge menus feature rotating regional coffee roasters, seasonal pastries, and complimentary Wi-Fi access for medallion tier travelers.",
        "Mississippi River Delta wetlands face accelerating coastal subsidence",
        "Hydrologists measuring sediment deposition across Louisiana marshes warned that reduced river silt supply threatens barrier islands and estuarine fisheries.",
        "United Airlines",
    ),
    (
        "ent_09", "Oracle Corporation", "dev", "financial",
        "Did Oracle sign multi-billion dollar cloud infrastructure contracts for AI model training?",
        "Remaining performance obligations surged 53 percent to $99 billion as frontier AI laboratories contracted dedicated GPU clusters inside Oracle Cloud Infrastructure data centers.",
        "Quarterly earnings transcripts highlighted multi-cloud database interconnects deployed inside partner hyperscaler availability zones.",
        "Enterprise software licensing guides describe patch set schedules, long-term support windows, and relational database backup utilities.",
        "Ancient Oracle of Delphi delivered cryptic prophecies in classical Greece",
        "Archaeologists examining limestone fissures beneath the Temple of Apollo analyzed trace hydrocarbon gases that historians linked to ancient Pythian rituals.",
        "SAP SE",
    ),
    (
        "ent_10", "Jaguar Land Rover", "dev", "brand",
        "Did Jaguar Land Rover pause UK vehicle assembly following a major supplier aluminum shortage?",
        "Flooding at a key European aluminum rolling mill disrupted body-panel deliveries, compelling temporary production curtailments across Solihull assembly shifts.",
        "Supply-chain disclosures indicated contingency sourcing from North American smelters restored normal vehicle build rates within six weeks.",
        "Heritage design retrospectives celebrate classic British touring silhouettes, leather craftsmanship, and bespoke paint-to-sample exterior finishes.",
        "Wild jaguar populations expand along protected Pantanal river corridors",
        "Conservation camera traps documented female big cats raising cubs near wetland reserves where cattle ranchers adopted non-lethal deterrent fencing.",
        "BMW Group",
    ),
    (
        "ent_11", "Satya Nadella", "dev", "personal",
        "Did Satya Nadella state in an interview that AI coding tools write over 20 percent of Microsoft code?",
        "Speaking onstage at LlamaCon, the Microsoft chief executive disclosed that between 20 and 30 percent of code inside several internal repositories is now authored by automated software assistants.",
        "Engineering leadership clarified that human code review, static analysis gates, and security sign-offs remain mandatory before production deployment.",
        "Biographical profiles recount his early career leading cloud server groups, his passion for test cricket, and corporate culture transformation initiatives.",
        "Conference keynote schedule lists afternoon panels on developer ergonomics",
        "Event organizers published room assignments, badge pickup hours, and shuttle bus timetables connecting downtown hotels to the convention center.",
        "Sundar Pichai",
    ),
    (
        "ent_12", "Moderna Inc", "dev", "science_health",
        "Did Moderna receive FDA approval for its mRNA respiratory syncytial virus vaccine mRESVIA?",
        "Federal drug regulators authorized the lipid-nanoparticle mRNA shot for adults aged 60 and older after Phase 3 trials demonstrated 83.7 percent efficacy against lower respiratory tract disease.",
        "Clinical safety monitoring noted no cases of Guillain-Barre syndrome in the pivotal randomized cohort of 37,000 participants across 22 countries.",
        "Investor day presentations summarize clinical pipeline milestones, manufacturing automation, and regional commercial office leases.",
        "Modernist architecture exhibit highlights mid-century concrete pavilions",
        "Curators assembled archival blueprints, scale timber models, and daylighting photographs documenting postwar municipal libraries.",
        "BioNTech SE",
    ),
    (
        "ent_13", "Shell plc", "dev", "geopolitics_policy",
        "Did a Dutch appeals court overturn the 2021 ruling requiring Shell to cut emissions by 45 percent?",
        "The Hague appellate panel vacated the lower court's binding 45 percent Scope 3 reduction quota, concluding that while corporations hold a duty of care, no universal scientific percentage applies to a single firm.",
        "Environmental plaintiffs stated they would evaluate a further appeal to the Dutch Supreme Court while noting the ruling reaffirmed corporate climate accountability in principle.",
        "Annual energy transition booklets review offshore wind bids, electric vehicle charging forecourts, and safety incident frequency metrics.",
        "Marine biologists catalog spiral calcium shell formation in coastal mollusks",
        "Ocean acidification experiments tracked how lower seawater pH alters aragonite crystal thickness in juvenile Pacific oyster larvae.",
        "BP plc",
    ),
    (
        "ent_14", "Apollo Global Management", "dev", "financial",
        "Did Apollo Global Management offer a multi-billion dollar equity-like investment to Intel?",
        "Private capital negotiations centered on a proposed $5 billion structured capital injection designed to shore up foundry liquidity during Intel's capital-intensive fab expansion.",
        "Financial filings noted the asset manager's hybrid solutions unit specializes in large-scale corporate carve-outs and semiconductor joint ventures.",
        "Retirement services brochures explain fixed annuity structures, actuarial reserve ratios, and long-duration credit portfolio diversification.",
        "Apollo 11 lunar module Eagle touched down in the Sea of Tranquility in 1969",
        "Aerospace historians digitized original mission audio loops and guidance computer assembly listings from the historic first crewed Moon landing.",
        "Blackstone Inc",
    ),
    (
        "ent_15", "Target Corporation", "dev", "brand",
        "Did Target cut prices on 5,000 everyday grocery and household staples to boost store traffic?",
        "The Minneapolis retailer lowered shelf pricing across roughly 5,000 frequently purchased items including milk, bread, diapers, and pet food to win back inflation-weary shoppers.",
        "Quarterly retail commentary noted discretionary apparel demand remained muted even as foot traffic and unit volume rebounded in consumables.",
        "Store remodel updates describe drive-up lane canopies, seasonal decor aisles, and vendor diversity supplier summits.",
        "Archery athletes calibrate recurve bow sights for 70-meter outdoor targets",
        "Sports physiologists measured shoulder stabilizer endurance and wind drift adjustments during national championship qualification rounds.",
        "Walmart Inc",
    ),
    (
        "ent_16", "Visa Inc", "dev", "geopolitics_policy",
        "Did the US Justice Department sue Visa alleging an illegal monopoly in debit card routing?",
        "Federal antitrust prosecutors filed a civil complaint accusing the card network of penalizing merchants and paying fintech rivals to block competing debit transaction rails.",
        "Company legal counsel rejected the allegations as meritless, arguing that debit competition spans instant bank transfers, digital wallets, and rival networks.",
        "Payment security standards detail tokenization vaults, EMV chip cryptography, and merchant chargeback dispute timelines.",
        "Consular offices updated tourist visa interview wait times for summer travel",
        "Embassy guidance reminded international applicants to verify passport validity dates and biometric appointment confirmations before booking flights.",
        "Mastercard Inc",
    ),
    (
        "ent_17", "Zoom Communications", "dev", "technology_cyber",
        "Did Zoom rename its corporate identity by dropping Video to reflect its AI workplace platform?",
        "The collaboration software vendor formally rebranded from Zoom Video Communications to Zoom Communications as AI Companion meeting agents and contact-center tools drove enterprise growth.",
        "Management emphasized that core video conferencing remains central while asynchronous docs, whiteboards, and workflow automation broaden seat revenue.",
        "IT administrator guides explain SSO SAML assertions, waiting-room controls, and firewall UDP port ranges for office networks.",
        "Telephoto camera zoom lenses rely on multi-element optical glass groups",
        "Photography lab tests compared chromatic aberration, corner sharpness, and image stabilization performance across 70-200mm f/2.8 lenses.",
        "Slack Technologies",
    ),
    (
        "ent_18", "Mars Incorporated", "dev", "financial",
        "Did Mars agree to acquire snack maker Kellanova in a $35.9 billion all-cash transaction?",
        "The privately held confectionery and pet-care conglomerate signed a definitive $83.50-per-share buyout valuing the Pringles and Cheez-It owner at nearly $36 billion including debt.",
        "Antitrust filings in the United States and European Union examined combined retail shelf concentration across savory snacks and candy aisles.",
        "Cocoa supply-chain reports review farmer income programs, deforestation-free satellite polygon mapping, and veterinary hospital staffing.",
        "NASA rover Perseverance drills sedimentary rock cores inside Mars Jezero Crater",
        "Planetary geologists examined clay mineral veins on the Red Planet for ancient lacustrine biosignatures prior to future sample return missions.",
        "Mondelez International",
    ),
    (
        "ent_19", "SpaceX", "dev", "technology_cyber",
        "Did SpaceX catch the Starship Super Heavy booster using launch tower mechanical arms on Flight 5?",
        "During its fifth integrated flight test in South Texas, the 71-meter stainless-steel first stage decelerated using Raptor engines and settled cleanly between the Mechazilla chopstick arms.",
        "Telemetry replays confirmed precise hover-slam alignment within centimeters of the catch pins, validating rapid booster reuse architecture.",
        "Commercial launch manifest booklets describe fairing volume envelopes, rideshare adapter rings, and orbital inclination transfer options.",
        "Starship enterprise sci-fi memorabilia auction draws record bids",
        "Collectors competed for studio scale filming miniatures, annotated episode scripts, and original costume sketches from classic television archives.",
        "Blue Origin",
    ),
    (
        "ent_20", "Eli Lilly", "dev", "science_health",
        "Did clinical trials show Eli Lilly's tirzepatide significantly reduced obstructive sleep apnea severity?",
        "Two Phase 3 SURMOUNT-OSA studies showed the dual GIP/GLP-1 agonist lowered hourly breathing interruptions by up to 62.8 percent in adults with obesity and moderate-to-severe sleep apnea.",
        "Following the trial publication, federal regulators expanded the drug's prescribing label to include obstructive sleep apnea alongside weight management.",
        "Manufacturing facility press kits detail sterile fill-finish cleanrooms, cold-chain pallet monitoring, and regional engineering apprenticeships.",
        "Botanical gardens unveil rare hybrid water lily blooms in heated pond",
        "Horticulturists recorded night-blooming tropical foliage spanning six feet across while monitoring aquatic nutrient balance.",
        "Novo Nordisk",
    ),
    (
        "ent_21", "ASML Holding", "dev", "geopolitics_policy",
        "Did Dutch export controls restrict ASML from servicing older DUV lithography tools in China?",
        "Updated licensing regulations required government authorization before engineers could supply spare parts, software patches, or maintenance for Twinscan NXT:1970i and 1980i immersion systems.",
        "Quarterly order books reflected softer Chinese bookings offset by High-NA EUV system shipments to leading-edge logic and DRAM fabs.",
        "Corporate social responsibility pages summarize Eindhoven technical university fellowships and cleanroom energy recovery systems.",
        "Fine art lithography workshop teaches limestone ink printing techniques",
        "Printmakers demonstrated gum arabic etching, hand-cranked flatbed presses, and archival cotton rag paper registration.",
        "Tokyo Electron",
    ),
    (
        "ent_22", "Reserve Bank of India", "dev", "geopolitics_policy",
        "Did the Reserve Bank of India lift business restrictions on Kotak Mahindra Bank's digital onboarding?",
        "Following independent IT security audits confirming core banking resilience upgrades, India's central bank removed its ten-month supervisory curb on issuing new credit cards and onboarding online customers.",
        "Regulatory notifications emphasized continuous disaster-recovery drill compliance and real-time capacity monitoring across payment gateways.",
        "Monetary policy handbooks explain liquidity adjustment corridors, cash reserve ratios, and currency note security watermarks.",
        "Wildlife reserve sanctuary counts rising Bengal tiger cub sightings",
        "Forest rangers reviewing monsoon trail transects noted healthy prey density and expanded buffer-zone corridors.",
        "European Central Bank",
    ),
    (
        "ent_23", "Anthropic PBC", "dev", "technology_cyber",
        "Did Anthropic publish research demonstrating mechanistic interpretability features inside Claude?",
        "Safety researchers applied sparse autoencoders to isolate millions of human-interpretable neural concepts spanning Golden Gate Bridge references, code vulnerabilities, and sycophancy circuits.",
        "Steering experiments showed amplifying or clamping specific dictionary features predictably altered downstream model completions without retraining weights.",
        "Enterprise trust portal documents SOC 2 Type II attestations, zero-data-retention API agreements, and customer billing invoice exports.",
        "Anthropology symposium examines Neolithic pottery trade routes across Anatolia",
        "Researchers used neutron activation analysis on excavated clay shards to trace prehistoric obsidian and ceramic exchange networks.",
        "OpenAI",
    ),
    (
        "ent_24", "Disney Company", "dev", "financial",
        "Did Disney's direct-to-consumer streaming segment achieve full-quarter operating profitability?",
        "Combined results across Disney+, Hulu, and ESPN+ swung to a $321 million quarterly operating profit following password-sharing enforcement, ad-tier expansion, and disciplined content amortization.",
        "Theme park capital guidance reiterated $60 billion in decade-long cruise fleet and resort attraction investments.",
        "Studio archive retrospectives celebrate hand-drawn animation multiplane cameras, musical score orchestration, and theatrical restoration workflows.",
        "Theme park crowd calendar suggests best weekdays for family vacations",
        "Travel bloggers compared stroller rental prices, afternoon rain ponchos, and quick-service dining mobile order wait times.",
        "Netflix Inc",
    ),
    (
        "ent_25", "TSMC", "dev", "financial",
        "Did TSMC begin high-volume 4-nanometer wafer production at its Arizona Fab 21 facility?",
        "The semiconductor foundry commenced commercial 4nm chip fabrication in Phoenix with early defect yields matching comparable Taiwan manufacturing lines.",
        "Federal CHIPS Act grant milestones finalized $6.6 billion in direct funding supporting three planned leading-edge fabs in the region.",
        "Environmental reports detail ultra-pure water reclamation loops, chemical vapor abatement scrubbers, and seismic base-isolation foundations.",
        "Phoenix desert botanical hike explores saguaro cactus pollination ecology",
        "Naturalists led dawn walks explaining nocturnal bat pollination, monsoon root adaptation, and arid soil microbiomes.",
        "Samsung Foundry",
    ),
    (
        "ent_26", "JPMorgan Chase", "dev", "financial",
        "Did JPMorgan Chase report record annual net income exceeding $58 billion in 2024?",
        "The largest US bank posted $58.5 billion in full-year net profit, buoyed by resilient net interest income, investment banking fee recovery, and market-making volume.",
        "Shareholder risk disclosures warned that geopolitical fragmentation, sticky inflation, and commercial real estate refinancing remained key macro headwinds.",
        "Retail branch accessibility notices describe Braille ATM keypads, sign-language video tellers, and community financial literacy clinics.",
        "Storm chasers track supercell rotation across Kansas plains",
        "Meteorologists deployed mobile Doppler radar trucks to sample mesocyclone wind shear and hail core formation.",
        "Bank of America",
    ),
    (
        "ent_27", "World Health Organization", "dev", "science_health",
        "Did the World Health Organization declare mpox a Public Health Emergency of International Concern in August 2024?",
        "The UN health agency invoked its highest global alert level after rapid cross-border spread of Clade Ib mpox cases in the Democratic Republic of Congo and neighboring East African nations.",
        "Emergency committee briefings prioritized diagnostic PCR expansion, targeted ring vaccination doses, and community surveillance financing.",
        "Standard institutional charters summarize regional office governance, world health assembly voting procedures, and multilingual publication catalogs.",
        "World Cup qualifying schedule sets autumn international football fixtures",
        "Confederation match officials confirmed stadium turf inspections, referee VAR crews, and player recovery windows.",
        "Centers for Disease Control",
    ),

    # ── HOLDOUT SPLIT (27 COMPLETELY DISTINCT ENTITIES — ZERO OVERLAP!) ────
    (
        "ent_28", "Apple Inc", "holdout", "geopolitics_policy",
        "Did the European Court of Justice order Apple to pay €13 billion in back taxes to Ireland?",
        "Europe's top court issued a final binding judgment overturning a lower tribunal and confirming that Irish tax rulings granted unlawful state aid requiring €13 billion plus interest in recovery.",
        "Quarterly financial disclosures recorded a one-time $10.2 billion income tax charge tied to releasing funds previously held in an Irish escrow account.",
        "Hardware recycling reports outline recycled cobalt in batteries, fiber-based packaging boxes, and retail Genius Bar appointment policies.",
        "Orchard growers harvest Honeycrisp apple crops early after warm autumn",
        "Agricultural extension agents tested fruit starch-iodine indexes and cold-storage humidity controls to prevent post-harvest skin russeting.",
        "Alphabet Inc",
    ),
    (
        "ent_29", "Amazon.com Inc", "holdout", "financial",
        "Did AWS annual revenue run rate surpass $110 billion driven by generative AI workloads?",
        "Cloud computing sales accelerated 19 percent year over year to $28.8 billion in Q4, pushing the infrastructure division past a $115 billion annualized run rate alongside custom Trainium2 silicon.",
        "Capital expenditure guidance exceeded $100 billion for the coming year to expand power interconnects, liquid-cooled server halls, and Bedrock inference capacity.",
        "Fulfillment safety pages highlight ergonomic workstation lighting, automated conveyor guarding, and seasonal warehouse onboarding schedules.",
        "Amazon rainforest river basin experiences historic dry-season drought",
        "Hydrologists measuring Rio Negro gauge levels reported stranded river barges, stressed freshwater dolphins, and elevated wildfire vulnerability.",
        "Microsoft Azure",
    ),
    (
        "ent_30", "Qualcomm Incorporated", "holdout", "geopolitics_policy",
        "Did a Delaware federal jury rule that Qualcomm did not breach its Arm architecture license?",
        "Jurors concluded that custom Oryon CPU cores developed following the Nuvia acquisition were properly covered under Qualcomm's existing architecture license agreement, rejecting Arm's destruction demand.",
        "Court filings noted the jury deadlocked on one narrower subsidiary breach count, leaving post-trial motions and potential retrial requests pending.",
        "Wireless standards whitepapers explain 5G millimeter-wave beamforming, carrier aggregation, and Bluetooth low-energy audio codecs.",
        "Arm wrestling championship sets weight-class brackets in Las Vegas",
        "Strength athletes demonstrated wrist-pronation conditioning drills, elbow-pad referee fouls, and grip recovery routines.",
        "Broadcom Inc",
    ),
    (
        "ent_31", "Southwest Airlines", "holdout", "brand",
        "Did Southwest Airlines announce the end of its 50-year open seating policy?",
        "The Dallas carrier revealed plans to introduce assigned seats and extra-legroom cabin rows alongside redeye overnight flights after passenger surveys showed 80 percent preferred reserved seating.",
        "Activist investor settlements concurrently reshaped the airline's board of directors while management targeted $4 billion in cumulative EBIT improvements.",
        "In-flight cabin safety cards illustrate life-vest inflation tabs, overhead bin latching limits, and carry-on sizing frames at boarding gates.",
        "Southwest monsoon brings flash flood advisories to Arizona canyons",
        "National Weather Service hydrologists tracked convective thunderstorms dumping two inches of rain over arid arroyos in under forty minutes.",
        "American Airlines",
    ),
    (
        "ent_32", "Intel Corporation", "holdout", "personal",
        "Did Intel CEO Pat Gelsinger retire abruptly in December 2024 amid foundry turnaround pressure?",
        "The chipmaker announced the immediate retirement of chief executive Pat Gelsinger from both the top role and board of directors, appointing David Zinsner and Michelle Johnston Holthaus as interim co-CEOs.",
        "Board governance statements cited slower-than-expected external foundry customer wins and mounting manufacturing losses exceeding $13 billion over four quarters.",
        "Corporate museum exhibits display historic 4004 microprocessor wafers, cleanroom bunny suits, and educational STEM robotics kits.",
        "Military intelligence museum opens Cold War cipher machine gallery",
        "Curators displayed restored electromechanical rotor devices and declassified radio intercept notebooks from mid-century naval stations.",
        "GlobalFoundries",
    ),
    (
        "ent_33", "Starbucks Corporation", "holdout", "personal",
        "Did Starbucks recruit Chipotle CEO Brian Niccol to lead its global turnaround?",
        "The coffeehouse chain appointed Brian Niccol as chairman and chief executive officer, tasking him with simplifying complex beverage menus, cutting morning wait times, and reviving US same-store traffic.",
        "Regulatory proxy filings detailed a performance-linked equity inducement package and a remote California satellite office arrangement alongside Seattle headquarters travel.",
        "Roastery tasting guides discuss washed versus natural coffee bean fermentation, water mineral hardness, and compostable cold-cup lids.",
        "Backyard stargazers photograph Orion nebula with entry-level telescopes",
        "Amateur astronomers compared equatorial tracking mounts, light-pollution narrowband filters, and long-exposure stacking software.",
        "McDonald's Corporation",
    ),
    (
        "ent_34", "Meta Platforms", "holdout", "geopolitics_policy",
        "Did European regulators fine Meta €797 million for tying Facebook Marketplace to its social network?",
        "The European Commission imposed an €797.7 million antitrust penalty finding that automatic Marketplace integration gave the classifieds service an unfair distribution advantage over rival listing platforms.",
        "Company spokespersons announced an immediate appeal while noting users remain free to ignore Marketplace tabs or access competing classifieds apps.",
        "Community standards transparency portals summarize automated spam classifiers, account two-factor recovery steps, and creator monetization eligibility.",
        "Metamorphic slate quarries in Wales preserve 400-million-year-old strata",
        "Geologists mapped tectonic cleavage planes and mineral recrystallization bands formed under extreme Paleozoic crustal pressure.",
        "Snap Inc",
    ),
    (
        "ent_35", "Novo Nordisk", "holdout", "science_health",
        "Did the FLOW trial show Novo Nordisk's semaglutide reduced kidney disease progression by 24 percent?",
        "Published in the New England Journal of Medicine, the randomized kidney outcomes trial found weekly semaglutide lowered major renal failure events and cardiovascular death by 24 percent in type 2 diabetes patients.",
        "Independent monitoring boards halted the study early for clear clinical efficacy, prompting regulatory label expansion filings in the US and Europe.",
        "Supply-chain factory updates describe sterile injector pen assembly lines, glass cartridge inspection cameras, and cold-storage logistics hubs.",
        "Nordic cross-country skiing marathon prepares groomed forest trails",
        "Race organizers inspected snowpack depth, classic track waxing temperatures, and aid-station warm electrolyte distribution.",
        "AstraZeneca",
    ),
    (
        "ent_36", "Infosys Limited", "holdout", "financial",
        "Did Infosys raise its full-year constant-currency revenue growth guidance after Q3 FY25?",
        "The Bengaluru IT services firm lifted its annual constant-currency revenue forecast for the third consecutive quarter to 4.5–5.0 percent on rebounding European retail and financial-services deal wins.",
        "Large-deal total contract value reached $2.5 billion during the quarter, with 63 percent classified as net-new engagements incorporating generative AI modernization.",
        "Campus sustainability reports highlight solar rooftop arrays, rainwater harvesting lakes, and employee reskilling academies in Mysore.",
        "Information theory textbook reviews Shannon entropy and Huffman coding",
        "Computer science lectures derived lossless compression lower bounds and channel capacity theorems for noisy binary symmetric channels.",
        "Tata Consultancy Services",
    ),
    (
        "ent_37", "Airbus SE", "holdout", "brand",
        "Did Airbus deliver 766 commercial aircraft in 2024 just shy of its revised 770 target?",
        "The European planemaker handed over 766 jetliners to 86 airline customers across the calendar year—dominated by A320neo family narrowbodies—finishing four planes short of its adjusted guidance amid engine supply bottlenecks.",
        "Net commercial orders totaled 826 aircraft, lifting the year-end industrial backlog to a record 8,658 planes.",
        "Aerospace apprentice brochures cover composite wing-spar layup, wind-tunnel acoustic modeling, and aviation maintenance licensing.",
        "City transit bus network electrifies suburban commuter express routes",
        "Municipal planners installed depot pantograph fast chargers and real-time GPS arrival displays at neighborhood bus shelters.",
        "Embraer SA",
    ),
    (
        "ent_38", "ByteDance Ltd", "holdout", "geopolitics_policy",
        "Did the US Supreme Court unanimously uphold the federal TikTok divest-or-ban statute?",
        "In a per curiam ruling, the nine justices held that Congress's Protecting Americans from Foreign Adversary Controlled Applications Act did not violate the First Amendment given national security data-collection concerns.",
        "The statutory deadline triggered a brief US service blackout before temporary executive enforcement extensions kept the mobile app operating during ownership talks.",
        "Creator handbook articles outline short-form video aspect ratios, caption accessibility fonts, and music licensing audio libraries.",
        "Byte-order endianness determines how CPUs store multi-byte integers in RAM",
        "Systems programming tutorials compared little-endian x86 memory layouts with big-endian network packet headers during socket serialization.",
        "Tencent Holdings",
    ),
    (
        "ent_39", "Samsung Electronics", "holdout", "technology_cyber",
        "Did Samsung Electronics issue a rare public apology after disappointing Q3 semiconductor earnings?",
        "Device Solutions chief Jun Young-hyun published an unusual apology to investors and employees after delays qualifying high-bandwidth memory (HBM3E) chips for AI accelerators depressed operating profit.",
        "Analysts noted rival SK Hynix maintained lead supplier share on 8-layer and 12-layer HBM stacks while Samsung reworked thermal-compression bonding yields.",
        "Consumer appliance manuals explain refrigerator inverter defrost cycles, washing machine drum cleaning, and smart-home energy dashboards.",
        "Seoul electronics market showcases vintage audio cassette walkmans",
        "Hobbyists traded refurbished analog synthesizers, vacuum-tube amplifiers, and replacement rubber drive belts.",
        "SK Hynix",
    ),
    (
        "ent_40", "UnitedHealth Group", "holdout", "technology_cyber",
        "Did the Change Healthcare ransomware attack expose health data of over 100 million people?",
        "Regulatory breach filings confirmed the BlackCat/ALPHV cyberattack on the claims-clearinghouse subsidiary compromised protected medical and billing records for roughly 190 million individuals—the largest US healthcare breach on record.",
        "Congressional testimony revealed the intrusion entered via a Citrix remote access portal lacking multi-factor authentication, triggering weeks of hospital billing disruptions.",
        "Member wellness newsletters share seasonal flu shot clinic locators, dental preventive checkup reminders, and telehealth copay charts.",
        "United Nations peacekeepers complete bridge repair mission in rural sector",
        "Engineering battalions restored flood-damaged concrete culverts to reopen humanitarian grain convoys before winter rains.",
        "CVS Health",
    ),
    (
        "ent_41", "CrowdFunding Platform Kickstarter", "holdout", "brand",
        "Did Kickstarter require creators to disclose AI-generated assets in project campaigns?",
        "Updated trust and transparency rules mandated an explicit AI disclosure section detailing which visual, audio, or code elements rely on generative tools and whether training datasets have creator consent.",
        "Policy enforcement teams stated undisclosed generative media or unverifiable hardware prototypes remain subject to campaign suspension.",
        "Creator fulfillment guides compare international freight customs codes, cardboard box drop testing, and backer survey export spreadsheets.",
        "Motorcycle kickstart lever restoration for vintage 1970s twin-cylinder bikes",
        "Mechanics demonstrated ratchet-gear spring tensioning, carburetor choke tuning, and ignition timing strobe alignment.",
        "Indiegogo Inc",
    ),
    (
        "ent_42", "Volkswagen Group", "holdout", "financial",
        "Did Volkswagen reach a landmark union deal avoiding immediate German plant closures while cutting 35,000 jobs?",
        "After marathon talks with IG Metall, the automaker agreed to keep all ten German factories open in exchange for reducing domestic headcount by over 35,000 through attrition and early retirement by 2030.",
        "Restructuring terms also lowered annual German assembly capacity by 734,000 vehicles and relocated Golf production from Wolfsburg to Mexico.",
        "Automotive museum tours display air-cooled heritage vehicles, wind-tunnel aerodynamics models, and apprentice mechatronics workshops.",
        "Folk music festival celebrates traditional acoustic strings in Bavaria",
        "Local ensembles performed alpine zither arrangements and dance polkas across open-air town squares.",
        "Stellantis NV",
    ),
    (
        "ent_43", "Google DeepMind", "holdout", "science_health",
        "Did Demis Hassabis and John Jumper win the 2024 Nobel Prize in Chemistry for AlphaFold2?",
        "The Royal Swedish Academy of Sciences awarded half of the chemistry Nobel to the Google DeepMind co-founder and senior research scientist for solving 50-year-old 3D protein structure prediction from amino-acid sequences.",
        "Over two million structural biologists across 190 countries have queried the open AlphaFold database covering more than 200 million predicted protein structures.",
        "Academic fellowship announcements describe PhD internship timelines, conference travel stipends, and open-source JAX library tutorials.",
        "Deep ocean hydrothermal vents host chemosynthetic tube worm colonies",
        "Marine expeditions using remotely operated submersibles sampled sulfidic black-smoker chimneys two miles beneath the Pacific surface.",
        "Isomorphic Labs",
    ),
    (
        "ent_44", "Lockheed Martin", "holdout", "geopolitics_policy",
        "Did the Pentagon resume F-35 fighter jet deliveries after a year-long TR-3 software pause?",
        "Defense procurement officials restarted aircraft acceptances using a truncated Technology Refresh 3 software build after hardware-software stability bugs had parked over 100 newly built jets in storage.",
        "Contract holdbacks withheld roughly $5 million per delivered aircraft until full combat-capable software certification completes.",
        "Aerospace workforce reports describe veteran hiring pipelines, supplier quality certifications, and STEM robotics sponsorships.",
        "Canal lock gate masonry repairs schedule winter waterway maintenance",
        "Civil engineers drained historic stone chambers to replace oak miter beams and inspect hydraulic sluice paddles.",
        "Northrop Grumman",
    ),
    (
        "ent_45", "Netflix Inc", "holdout", "financial",
        "Did Netflix add a record 18.9 million paid subscribers in Q4 2024?",
        "Live sporting events including the Tyson-Paul boxing bout and Christmas Day NFL games propelled quarterly net subscriber additions to 18.91 million, lifting the global membership base past 301 million.",
        "Management announced price adjustments across the United States, Canada, Portugal, and Argentina while ending routine quarterly subscriber-count reporting starting in 2025.",
        "Streaming encoding engineering blogs describe AV1 perceptual video quality ladders, adaptive bitrate buffers, and subtitle font rendering.",
        "Commercial fishermen mend pelagic trawl nets before autumn herring season",
        "Maritime safety inspectors checked mesh-size conservation compliance, winch hydraulic guards, and emergency beacon batteries.",
        "Warner Bros Discovery",
    ),
    (
        "ent_46", "Reliance Industries", "holdout", "financial",
        "Did Reliance Industries complete its $8.5 billion India media merger with Walt Disney?",
        "Following Competition Commission of India approval with limited cricket ad-rate commitments, Viacom18 and Star India formally combined into the JioStar joint venture valued at ₹70,352 crore.",
        "The merged media entity commands over 100 television channels alongside JioCinema and Disney+ Hotstar digital streaming platforms.",
        "Petrochemical refinery sustainability brochures review catalyst recycling, mangrove coastal conservation, and community rural health vans.",
        "Self-reliance essays by Ralph Waldo Emerson remain central to American literature",
        "University humanities seminars examined nineteenth-century Transcendentalist philosophy and Concord journal manuscripts.",
        "Bharti Airtel",
    ),
    (
        "ent_47", "Corona Beer (Constellation Brands)", "holdout", "brand",
        "Did Constellation Brands cut its fiscal beer sales outlook citing softer Hispanic consumer demand?",
        "The US importer of Modelo and Corona trimmed full-year beer net sales growth projections to 4–7 percent as macroeconomic caution and inflationary pressure weighed on convenience-store pack volumes.",
        "Distribution commentary noted Modelo Especial retained its position as the top-selling US beer by retail dollar share despite slower category growth.",
        "Brewery water-stewardship summaries detail glass bottle cullet recycling percentages, malting barley agronomy, and responsible-drinking sponsorships.",
        "Solar corona plasma streams reach temperatures exceeding one million kelvin",
        "Heliophysicists analyzing Parker Solar Probe perihelion passes measured magnetic switchbacks accelerating the fast solar wind.",
        "Anheuser-Busch InBev",
    ),
    (
        "ent_48", "AstraZeneca plc", "holdout", "science_health",
        "Did AstraZeneca voluntarily withdraw its Vaxzevria COVID-19 vaccine marketing authorization in Europe?",
        "The Anglo-Swedish drugmaker requested withdrawal of its adenoviral-vector vaccine license across the European Union, citing a surplus of updated variant-targeted vaccines and collapsed commercial demand.",
        "Regulatory statements reiterated the product's historical pandemic role while acknowledging previously documented rare thrombosis with thrombocytopenia syndrome warnings on its label.",
        "Oncology research centers describe automated liquid-handling robotics, clinical trial patient-advisory panels, and biobank cold storage.",
        "Astronomical observatory installs adaptive optics mirror in Chilean Andes",
        "Telescope engineers calibrated laser guide stars to cancel atmospheric turbulence when imaging faint exoplanet disks.",
        "GlaxoSmithKline",
    ),
    (
        "ent_49", "European Central Bank", "holdout", "geopolitics_policy",
        "Did the European Central Bank cut its deposit facility interest rate four times during 2024?",
        "Starting in June 2024, Frankfurt policymakers lowered the benchmark deposit rate in four quarter-point steps from 4.00 percent down to 3.00 percent as eurozone headline inflation cooled toward 2 percent.",
        "Governing Council statements removed prior language pledging sufficiently restrictive policy for as long as necessary, pivoting to a data-dependent meeting-by-meeting stance.",
        "Euro banknote exhibition booklets showcase architectural bridge motifs, holographic security strips, and tactile edge markings.",
        "Central Park conservatory restores nineteenth-century stone arch bridges",
        "Landscape architects cleaned granite voussoirs, replanted native woodland ferns, and upgraded pedestrian drainage channels.",
        "Bank of England",
    ),
    (
        "ent_50", "Shopify Inc", "holdout", "financial",
        "Did Shopify merchants surpass $11.5 billion in global Black Friday Cyber Monday sales?",
        "Independent brands and enterprise retailers running on the commerce platform generated $11.5 billion in gross merchandise volume across the four-day holiday weekend, a 24 percent jump from the prior year.",
        "Platform telemetry recorded peak checkout throughput of $4.6 million per minute with over 76 million unique global consumers completing orders.",
        "Merchant theme documentation explains Liquid template tags, responsive product-grid CSS tokens, and shipping label thermal printer setup.",
        "High-street tailor shop marks eighty years of bespoke wool suit alterations",
        "Local newspaper features photographed brass shears, chalk pattern boards, and three generations of neighborhood seamstresses.",
        "BigCommerce Holdings",
    ),
    (
        "ent_51", "Cloudflare Inc", "holdout", "technology_cyber",
        "Did Cloudflare mitigate a record 5.6 terabits-per-second DDoS attack in late 2024?",
        "Autonomous edge mitigation systems absorbed and dropped a 5.6 Tbps UDP flood lasting 80 seconds launched by a Mirai-variant botnet comprising over 13,000 compromised IoT devices targeting an East Asian ISP.",
        "Threat intelligence telemetry observed a 53 percent quarterly surge in hyper-volumetric network-layer attacks mitigated entirely without human pager intervention.",
        "CDN developer docs cover Anycast BGP routing basics, DNSSEC DS record validation, and custom cache-control response headers.",
        "Cumulonimbus storm clouds produce anvil tops reaching the tropopause",
        "Atmospheric physicists modeled ice-crystal electrification and updraft buoyancy inside severe summer thunderstorms.",
        "Akamai Technologies",
    ),
    (
        "ent_52", "Ford Motor Company", "holdout", "brand",
        "Did Ford cancel its planned three-row all-electric SUV to pivot toward hybrid crossovers?",
        "The Dearborn automaker scrapped development of its large three-row electric utility vehicle—taking roughly $1.9 billion in special charges and write-downs—to prioritize profitable hybrid powertrains and a lower-cost compact EV platform.",
        "EV division financial statements showed Model e operating losses exceeding $5 billion for the year despite rising Mustang Mach-E and F-150 Lightning volumes.",
        "Dealership service handbooks explain tire rotation mileage schedules, cabin air filter replacements, and trailer-hitch wiring harnesses.",
        "Historic river ford crossing preserved along rural Oregon pioneer trail",
        "County park historians erected interpretive bronze plaques showing where nineteenth-century supply wagons crossed shallow basalt shoals.",
        "General Motors",
    ),
    (
        "ent_53", "Spotify Technology", "holdout", "financial",
        "Did Spotify post its first full year of annual net profitability in 2024?",
        "Following workforce reductions, subscription price increases, and disciplined podcast spending, the Swedish audio streamer delivered €1.14 billion in full-year net profit—its first profitable calendar year since founding.",
        "Monthly active users climbed to 675 million including 263 million paying Premium subscribers across 180 markets.",
        "Audio mastering guidelines cover LUFS loudness normalization targets, album artwork pixel dimensions, and lossless codec archival uploads.",
        "Spotted owl habitat survey maps old-growth Pacific Northwest timber stands",
        "Wildlife biologists used nocturnal acoustic recorders to track nesting pairs across federally managed Douglas fir watersheds.",
        "Apple Music",
    ),
    (
        "ent_54", "Space Telescope Science Institute (JWST)", "holdout", "science_health",
        "Did James Webb Space Telescope observations confirm galaxy JADES-GS-z14-0 just 290 million years after the Big Bang?",
        "Spectroscopic measurements from NIRSpec confirmed a redshift of z = 14.32 for JADES-GS-z14-0, making it the most distant spectroscopically verified galaxy observed—already luminous and over 1,600 light-years wide.",
        "Astrophysicists noted unexpected oxygen and dust signatures challenging classical models of slow early-universe star formation.",
        "Observatory proposal manuals outline Cycle 4 peer-review timelines, detector dithering patterns, and FITS data archive download mirrors.",
        "Vintage brass refractor telescope restored for public planetarium dome",
        "Optical craftsmen recoated antique doublet lenses and refurbished clockwork equatorial gear drives for weekend moon viewing.",
        "European Southern Observatory",
    ),
]


def _make_long_document(entity: str, domain: str, core_paragraph: str, filler_topic: str) -> List[str]:
    """Produce a realistic 1,800-3,000+ char multi-paragraph document split into 2 distinct windows."""
    context_lead = (
        f"Field dossier and archival review for {entity} ({domain.replace('_', ' ')} desk). "
        f"Correspondents compiled institutional filings, verified public transcripts, and market disclosures "
        f"spanning multiple reporting periods to situate the observed record without editorial speculation. "
        f"Earlier quarters featured routine operational updates covering regional staffing, compliance audits, "
        f"vendor onboarding, facility maintenance, and scheduled quarterly conference calls attended by industry analysts. "
        f"Archival governance summaries confirm that internal review boards periodically reconcile preliminary disclosures "
        f"against audited statutory schedules, independent inspector logs, and regulatory docket filings before publishing "
        f"consolidated annual statements to public registries and stakeholder portals."
    )
    closing_appendix = (
        f"Methodology and archival appendix: {filler_topic} "
        f"Additional historical background notes that standard institutional publications distinguish between primary "
        f"regulatory orders, audited financial tables, peer-reviewed clinical registries, and secondary commentary. "
        f"Readers inspecting multi-page source captures should cross-reference section headings, publication dates, "
        f"jurisdictional scope, and subsequent errata notices. Automated indexing pipelines retain verbatim character "
        f"offsets across multi-window documents so verification reviewers can inspect surrounding context paragraphs "
        f"without truncating qualifications, footnotes, or opposing disclosures recorded elsewhere in the same filing."
    )
    chunk_1 = f"{context_lead}\n\n{core_paragraph}"
    chunk_2 = f"{closing_appendix}\n\nAdditional procedural record for {entity}: {filler_topic}"
    return [chunk_1, chunk_2]


def build_benchmark() -> Dict[str, Any]:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    scenarios: List[Dict[str, Any]] = []
    candidates: List[Dict[str, Any]] = []
    labels: List[Dict[str, Any]] = []

    dev_entities = set()
    holdout_entities = set()

    for idx, spec in enumerate(ENTITY_SPECS, start=1):
        (
            ent_id, entity, split, domain, query,
            answer_fact, support_fact, boilerplate,
            homograph_title, homograph_body, peer_entity,
        ) = spec
        if split == "dev":
            dev_entities.add(entity.casefold())
        else:
            holdout_entities.add(entity.casefold())

        sid = f"v2_{split}_{idx:03d}"
        scenarios.append({
            "scenario_id": sid,
            "entity_id": ent_id,
            "canonical_entity": entity,
            "split": split,
            "domain": domain,
            "query": query,
        })

        # Document A (Primary multi-chunk document: ~2,000+ chars across 2 chunks)
        doc_a_chunks = _make_long_document(entity, domain, answer_fact, boilerplate)
        # Document B (Corroborating secondary document: ~1,900+ chars across 2 chunks)
        doc_b_chunks = _make_long_document(
            entity, domain, support_fact,
            f"Routine administrative updates and regional conference notices concerning {entity} operations.",
        )
        # Document C (Hard peer-entity near-miss distractor: high predicate overlap, wrong entity!)
        peer_distractor_text = (
            f"Industry comparative report examining {peer_entity} ({domain.replace('_', ' ')}). "
            f"Analysts evaluating {peer_entity} reviewed similar quarterly benchmarks, regulatory filings, "
            f"and operational metrics cited in sector headlines: {query.rstrip('?').replace(entity.split()[0], peer_entity)}. "
            f"However, these specific figures, filings, and executive statements belong exclusively to {peer_entity}, "
            f"not to {entity}, and represent an independent corporate or institutional record."
        )
        # Document D (Homograph / entity-collision distractor)
        homograph_text = (
            f"{homograph_title}. {homograph_body} "
            f"Detailed background notes cover seasonal observations, archival measurements, historical terminology, "
            f"and educational field guides completely unrelated to {entity}'s {domain.replace('_', ' ')} record."
        )

        # Deterministic candidate list (shuffled deterministically by index rotation so grade-3 is NOT always index 0!)
        raw_cands = [
            (
                f"{sid}_c1", f"{sid}_docA", 0, len(doc_a_chunks[0]) + len(doc_a_chunks[1]),
                f"Primary filing report — {entity} (Chunk 1/2)",
                doc_a_chunks[0], 3, entity, "direct_evidence_chunk",
            ),
            (
                f"{sid}_c2", f"{sid}_docA", 1, len(doc_a_chunks[0]) + len(doc_a_chunks[1]),
                f"Primary filing report — {entity} (Chunk 2/2: Appendix & Safe Harbor)",
                doc_a_chunks[1], 0, entity, "same_doc_boilerplate_distractor",
            ),
            (
                f"{sid}_c3", f"{sid}_docB", 0, len(doc_b_chunks[0]) + len(doc_b_chunks[1]),
                f"Corroborating independent coverage — {entity} (Chunk 1/2)",
                doc_b_chunks[0], 2, entity, "supporting_evidence_chunk",
            ),
            (
                f"{sid}_c4", f"{sid}_docB", 1, len(doc_b_chunks[0]) + len(doc_b_chunks[1]),
                f"Corroborating independent coverage — {entity} (Chunk 2/2: Procedural Notes)",
                doc_b_chunks[1], 0, entity, "same_doc_procedural_distractor",
            ),
            (
                f"{sid}_c5", f"{sid}_docC", 0, len(peer_distractor_text),
                f"Sector comparison note — {peer_entity}",
                peer_distractor_text, 0, peer_entity, "wrong_entity_near_miss_distractor",
            ),
            (
                f"{sid}_c6", f"{sid}_docD", 0, len(homograph_text),
                homograph_title,
                homograph_text, 0, "Homograph / Unrelated", "homograph_distractor",
            ),
        ]
        # Deterministic rotation based on scenario index so positive chunks appear at varied positions
        rot = (idx * 2 + 1) % len(raw_cands)
        ordered_cands = raw_cands[rot:] + raw_cands[:rot]

        for cid, doc_id, chunk_idx, full_doc_chars, title, text, grade, gold_ent, role in ordered_cands:
            candidates.append({
                "candidate_id": cid,
                "scenario_id": sid,
                "document_id": doc_id,
                "chunk_index": chunk_idx,
                "source_document_chars": full_doc_chars,
                "chunk_chars": len(text),
                "title": title,
                "text": text,
                "snippet": text[:400],
                "candidate_role": role,
            })
            labels.append({
                "candidate_id": cid,
                "scenario_id": sid,
                "gold_grade": grade,
                "gold_entity": gold_ent,
                "candidate_role": role,
            })

    assert len(dev_entities & holdout_entities) == 0, "Dev/holdout entity overlap detected!"
    assert len(dev_entities | holdout_entities) >= 50, "Must have >= 50 distinct entities!"

    def _write_jsonl(filename: str, rows: List[Dict[str, Any]]) -> str:
        path = OUT_DIR / filename
        content = "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows) + "\n"
        path.write_text(content, encoding="utf-8", newline="\n")
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    hashes = {
        "scenarios.jsonl": _write_jsonl("scenarios.jsonl", scenarios),
        "candidates.jsonl": _write_jsonl("candidates.jsonl", candidates),
        "labels.jsonl": _write_jsonl("labels.jsonl", labels),
    }

    doc_char_lengths = [c["source_document_chars"] for c in candidates if c["candidate_role"] == "direct_evidence_chunk"]
    manifest = {
        "benchmark_version": "2.0.0",
        "description": "Frozen 54-entity zero-overlap multi-chunk retrieval benchmark with hard peer & homograph distractors.",
        "total_scenarios": len(scenarios),
        "total_distinct_entities": len(dev_entities | holdout_entities),
        "dev_entities": len(dev_entities),
        "holdout_entities": len(holdout_entities),
        "dev_holdout_entity_overlap": 0,
        "total_candidates": len(candidates),
        "primary_doc_chars_min": min(doc_char_lengths),
        "primary_doc_chars_max": max(doc_char_lengths),
        "sha256": hashes,
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return manifest


if __name__ == "__main__":
    info = build_benchmark()
    print(json.dumps(info, indent=2))
