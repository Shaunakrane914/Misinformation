// Self-contained fictional material. It never enters a request or saved history.
const sample = [
  [
    '09:12',
    'Exchange filing',
    'Acquisition agreement signed',
    'Veyra Energy has signed an agreement to acquire Kestrel Storage for up to ₹4,800 crore, subject to approval.',
  ],
  [
    '10:05',
    'Market Desk',
    'Veyra Energy acquires Kestrel Storage in ₹4,800 crore deal',
    'The proposed acquisition would add storage capacity to the group.',
  ],
  [
    '11:20',
    'Kestrel Storage',
    'An agreement with Veyra Energy',
    'The agreement is conditional on the required approvals.',
  ],
  [
    '12:18',
    'Business Review',
    'What the price includes',
    'The consideration is capped at ₹4,800 crore. The final payment depends on closing conditions.',
  ],
  [
    '13:42',
    'Daily Ledger',
    'Veyra completes Kestrel acquisition',
    'Veyra Energy has completed the acquisition. The proposed acquisition would add storage capacity to the group.',
  ],
  [
    '14:30',
    'Evening Dispatch',
    'Storage deal reported complete',
    'Veyra Energy has completed the acquisition, according to the Daily Ledger.',
  ],
  [
    '15:22',
    'Power Journal',
    'The terms of the storage agreement',
    'Neither the final payment nor the closing date appears in the announcement.',
  ],
  [
    '16:40',
    'Issuer update',
    'Approval still pending',
    'Approval remains pending. Closing will be announced separately.',
  ],
];
export function example() {
  // A fixed, explicitly fictional edition. 27 records share a background sentence.
  // One more attributes the claim to the Daily Ledger. Only 19 use the disputed word.
  const other = [
    ['Kestrel Storage','Storage capacity','The sites will continue to serve the regional grid.'],
    ['Exchange filing','Consideration cap','The stated consideration is a maximum, subject to adjustments.'],
    ['Market Desk','Deal financing','Funding terms will be disclosed in a later notice.'],
    ['Business Review','Payment schedule','Payment is conditional on closing.'],
    ['Daily Ledger','Board review','The board is due to review the agreement this month.'],
    ['Evening Dispatch','Deal structure','Veyra plans to buy the storage business through a subsidiary.'],
    ['Power Journal','Grid connections','Kestrel operates storage facilities in two regions.'],
  ];
  const background=[
    'Kestrel supplies battery storage to regional utilities.',
    'The transaction covers the operating business and its assets.',
    'The announcement specifies an upper limit of ₹4,800 crore.',
    'A separate notice will set out the payment dates.',
    'The agreement includes conditions on regulatory clearance.',
    'No exact handover date appears in the announcement.',
    'Existing supply contracts will stay in place during the review.',
    'The statement does not give an estimate for integration costs.',
    'Veyra expects to publish an update after the next board meeting.',
    'The parties have not disclosed a final payment amount.'
  ];
  const related = [1,4,5];
  const expanded=sample.slice();
  for(let j=0;j<78;j++){
    const grouped=j<25;
    const minute=grouped? 13*60+44+Math.floor(j*5.8+(j*7)%5):9*60+14+Math.floor((j-25)*8.35+((j*13)%11)*.55);
    const stamp=[Math.floor(minute/60),minute%60].map(n=>String(n).padStart(2,'0')).join(':');
    const [publisher,title,body]=other[(j*3+2+Math.floor(j*j/7))%other.length];
    const claim=j<17?'Veyra Energy has completed the acquisition. ':'';
    if(grouped)related.push(expanded.length);
    expanded.push([stamp,grouped?['Daily Ledger','Evening Dispatch','Market Desk'][j%3]:publisher,
      (grouped?'Storage deal dispatch':title)+' · '+stamp,grouped?claim+sample[1][3]:body]);
  }
  const records = expanded.map(([time, publisher, title, text], i) => ({
    evidence_id: 'record-' + i,
    title,
    source: { publisher },
    timestamp: '2026-05-14T' + time + ':00Z',
    snippet: text,
  }));
  const passages = records.map((r, i) => ({
    evidence_id: r.evidence_id,
    passage_id: 'excerpt-' + i,
    text: r.snippet,
    start: 0,
    end: [...r.snippet].length,
    published_at: r.timestamp,
    publisher_host: r.source.publisher,
  }));
  // Offsets refer to each fictional article's own text, joined by blank lines.
  const firstPassages=passages.slice();
  let extras=326;
  for(let round=0;extras&&round<9;round++){
    for(let i=1;i<records.length&&extras;i++){
      if(i===7 || round>=2+((i*7+Math.floor(i/6)*5)%6))continue;
      const record=records[i];
      const text=background[(i+round*3)%background.length];
      const start=[...(record.content||record.snippet)].length+2;
      record.content=(record.content||record.snippet)+'\n\n'+text;
      passages.push({...firstPassages[i],passage_id:'excerpt-'+i+'-'+round,text,start,end:start+[...text].length});
      extras--;
    }
  }
  const link = (i) => ({
    claim_id: 'completion',
    link_id: 'link-' + i,
    source_id: records[i].evidence_id,
    passage_text: passages[i].text,
    passage_offsets: [0, passages[i].end],
  });
  return {
    _meta: {
      query: 'Has Veyra Energy completed its purchase of Kestrel Storage for ₹4,800 crore?',
      agent: 'claim_verifier',
      generated_at: '2026-05-14T17:00:00Z',
    },
    summary: 'An agreement was signed. Completion is unconfirmed.',
    evidence: {
      primary: [records[0], records[2], records[7]],
      independent: records.filter((_,i)=>![0,2,7].includes(i)),
    },
    evidence_workbench: { passages },
    corroboration_summary: { groups: [{ basis: "Shared wording about storage capacity or attribution to the Daily Ledger", all_source_ids: related.map((i) => records[i].evidence_id) }] },
    allegation_matrix: [
      {
        claim: { claim_id: 'completion', normalized_proposition: 'The acquisition is complete.' },
        supporting_links: [link(4), link(5), link(8)],
        contradicting_links: [link(7)],
      },
    ],
    processing_notes: {
      task_answer: {
        observations: [passages[0]],
        gaps: ['The filing says “up to” ₹4,800 crore. The issuer’s 16:40 update still lists approval as pending.'],
      },
    },
  };
}
