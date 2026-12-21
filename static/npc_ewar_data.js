// EWAR tag data for the wave helper's "kill first" callout and row badges.
// Schema: window.NPC_EWAR_TAGS['<exact NPC name>']={tags:['scram'|'point'|'web'|'paint'],src:'https://...'}
// To add an NPC: one line below with the exact expanded name (see NpcEwar.expandNames in npc_ewar.js),
// a source URL that states the EWAR, then bump the ?v= token of this file in templates/react.html.
// To add a tag: add it to EWAR_TAG_INFO (lower priority number = kill first) and a .ewar-<tag> rule in stats_wave.css.
window.EWAR_TAG_INFO={scram:{label:'Scram',title:'Warp scrambler',priority:1},point:{label:'Point',title:'Warp disruptor',priority:2},web:{label:'Web',title:'Stasis webifier',priority:3},paint:{label:'Paint',title:'Target painter',priority:4}};
window.NPC_EWAR_TAGS={
'Arch Gistum Defeater':{tags:['paint'],src:'https://wiki.eveuniversity.org/Angel_Haven'},
'Arch Gistum Smasher':{tags:['paint'],src:'https://wiki.eveuniversity.org/Angel_Haven'},
'Arch Gistum Breaker':{tags:['paint'],src:'https://wiki.eveuniversity.org/Angel_Haven'}
};
