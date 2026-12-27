// Per-wave EWAR tags for the wave helper's "kill first" callout and row badges.
// Source of truth is the EVE University wiki page of each site (EWAR_SOURCES); the wiki marks EWAR per spawn row,
// so tags are keyed site > variant > wave title > the row's exact names string (row[3] in site_data*.js), never by NPC name alone:
// the same NPC carries EWAR in one wave and none in another.
// To add or fix one: find the row in site_data*.js, add its names string under the right wave, bump the ?v= token in templates/react.html.
// To add a tag: add it to EWAR_TAG_INFO (lower priority number = kill first) and a .ewar-<tag> rule in app.css (stats_wave section).
window.EWAR_TAG_INFO={scram:{label:'Scram',title:'Warp scrambler',priority:1},point:{label:'Point',title:'Warp disruptor',priority:2},web:{label:'Web',title:'Stasis webifier',priority:3},paint:{label:'Paint',title:'Target painter',priority:4},neut:{label:'Neut',title:'Energy neutralizer',priority:5}};
window.EWAR_SOURCES={
"Angel Forlorn Den":"https://wiki.eveuniversity.org/Angel_Forlorn_Den",
"Angel Forlorn Hideaway":"https://wiki.eveuniversity.org/Angel_Forlorn_Hideaway",
"Angel Forlorn Hub":"https://wiki.eveuniversity.org/Angel_Forlorn_Hub",
"Angel Forlorn Rally Point":"https://wiki.eveuniversity.org/Angel_Forlorn_Rally_Point",
"Angel Forsaken Den":"https://wiki.eveuniversity.org/Angel_Forsaken_Den",
"Angel Forsaken Hub":"https://wiki.eveuniversity.org/Angel_Forsaken_Hub",
"Angel Forsaken Rally Point":"https://wiki.eveuniversity.org/Angel_Forsaken_Rally_Point",
"Angel Haven":"https://wiki.eveuniversity.org/Angel_Haven",
"Angel Hidden Den":"https://wiki.eveuniversity.org/Angel_Hidden_Den",
"Angel Hidden Hub":"https://wiki.eveuniversity.org/Angel_Hidden_Hub",
"Angel Hidden Rally Point":"https://wiki.eveuniversity.org/Angel_Hidden_Rally_Point",
"Angel Rally Point":"https://wiki.eveuniversity.org/Angel_Rally_Point",
"Angel Refuge":"https://wiki.eveuniversity.org/Angel_Refuge",
"Angel Sanctum":"https://wiki.eveuniversity.org/Angel_Sanctum",
"Angel Yard":"https://wiki.eveuniversity.org/Angel_Yard"
};
window.WAVE_EWAR={
"Angel Forlorn Den":{
 "Default":{
  "5th Reinforcement":{"Elite Frigate class":["point", "web"]}
 }
},
"Angel Forlorn Hideaway":{
 "Default":{
  "Initial Group":{"Frigate class":["paint"]},
  "Wave 1":{"Frigate class":["paint"]},
  "Wave 3":{"Commander Frigate class":["paint"]}
 }
},
"Angel Forlorn Hub":{
 "Default":{
  "Initial Defenders":{"Arch Gistii Hijacker / Outlaw / Rogue / Thug":["point"]},
  "2nd Reinforcement":{"Gist Cherubim / Nephilim / Saint / Seraphim / Warlord":["paint"]},
  "3rd Reinforcement":{"Arch Gistii Outlaw / Thug":["web"]}
 }
},
"Angel Forlorn Rally Point":{
 "Default":{
  "2nd Reinforcement":{"Battleship class":["paint"]}
 }
},
"Angel Forsaken Den":{
 "Default":{
  "1st Reinforcement":{"Elite Frigate class":["scram", "web"]},
  "5th Reinforcement":{"Elite Frigate class":["scram", "web"]}
 }
},
"Angel Forsaken Hub":{
 "Default":{
  "3rd Reinforcement":{"Arch Gistii Hijacker / Outlaw / Rogue / Thug":["scram", "web"]},
  "5th Reinforcement":{"Arch Gistii Ambusher / Hunter / Impaler / Raider":["scram", "web"]}
 }
},
"Angel Forsaken Rally Point":{
 "Default":{
  "Initial Defenders":{"Battleship class":["paint"]},
  "1st Reinforcement":{"Battleship class":["paint"]},
  "3rd Reinforcement":{"Elite Frigate class":["point"]}
 }
},
"Angel Haven":{
 "Gas Haven · Chemical Factory":{
  "2nd Reinforcement":{"Arch Gistii Outlaw / Thug":["point", "web"]},
  "3rd Reinforcement":{"Arch Gistii Nomad":["paint", "point", "web"]},
  "4th Reinforcement":{"Arch Gistii Nomad":["paint"]},
  "5th Reinforcement":{"Arch Gistii Hijacker / Rogue / Thug":["point", "web"], "Angel Dreadnought":["web"]}
 },
 "Rock Haven · Pirate Gate":{
  "2nd Reinforcement":{"Arch Gistii Hijacker / Outlaw / Thug":["point", "web"]},
  "3rd Reinforcement":{"Arch Gistii Nomad / Ruffian":["paint"]},
  "4th Reinforcement":{"Arch Gistum Defeater / Smasher / Breaker":["paint"]},
  "5th Reinforcement":{"Angel Dreadnought / Angel Domination Dreadnought":["neut"], "Angel Domination Titan":["neut"]}
 }
},
"Angel Hidden Den":{
 "Default":{
  "6th Reinforcement":{"Frigate class":["paint"]}
 }
},
"Angel Hidden Hub":{
 "Default":{
  "2nd Reinforcement":{"Gist Nephilim / Saint":["paint"]},
  "3rd Reinforcement":{"Gist Saint / Warlord":["paint"]},
  "4th Reinforcement":{"Gist Malakim / Nephilim / Warlord":["paint"]},
  "6th Reinforcement":{"Arch Gistum Crusher / Defeater / Smasher":["paint"]}
 }
},
"Angel Hidden Rally Point":{
 "Default":{
  "3rd Reinforcement":{"Battleship class":["paint"]}
 }
},
"Angel Rally Point":{
 "Workers Quarters":{
  "1st Reinforcement":{"Elite Frigate class":["point", "web"]},
  "2nd Reinforcement":{"Elite Frigate class":["point", "web"]}
 },
 "Fuel Silos":{
  "2nd Reinforcement":{"Elite Frigate class":["point", "web"]},
  "4th Reinforcement":{"Elite Frigate class":["point", "web"]},
  "7th Reinforcement":{"Battleship class":["paint"]}
 }
},
"Angel Refuge":{
 "Default":{
  "1st Reinforcement":{"Frigate class":["paint"]},
  "2nd Reinforcement":{"Frigate class":["paint"]}
 }
},
"Angel Sanctum":{
 "Ring":{
  "Third Wave":{"Arch Gistii Rogue / Hijacker / Thug":["point"]},
  "Fourth Wave · Final":{"Angel Dreadnought":["web"]}
 }
},
"Angel Yard":{
 "Shipyard":{
  "Wave 2":{"Cruiser class":["paint"]},
  "Wave 4":{"Cruiser class":["paint"]}
 },
 "Silo":{
  "Wave 3":{"Cruiser class":["paint"]},
  "Wave 4":{"Cruiser class":["paint"]}
 }
}
};
