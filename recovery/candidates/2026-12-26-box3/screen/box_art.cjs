// Original 192 × 146 artwork for the BOX3. Build with node and @resvg/resvg-js 2.6.2.
const { Resvg } = require('@resvg/resvg-js');
const fs = require('node:fs');
const path = require('node:path');
const body = `
<defs>
 <linearGradient id="fur" x2="0" y2="1">
  <stop stop-color="#fff9e8"/><stop offset=".62" stop-color="#fff2db"/><stop offset="1" stop-color="#ffdbb6"/>
 </linearGradient>
 <linearGradient id="ear" x2=".18" y2="1">
  <stop stop-color="#ffca73"/><stop offset="1" stop-color="#ff9353"/>
 </linearGradient>
 <linearGradient id="scarf" x2=".5" y2="1">
  <stop stop-color="#87f9d7"/><stop offset="1" stop-color="#35b9b7"/>
 </linearGradient>
</defs>
<!-- Curled striped tail, hindquarters, chest, neckerchief -->
<path d="M113 127Q139 135 159 125C187 112 164 88 169 82" stroke="#f08048" stroke-width="23" stroke-linecap="round" fill="none"/>
<path d="M130 127C178 130 169 108 168 93Q167 86 169 82" fill="none" stroke="#ffba64" stroke-width="17" stroke-linecap="round"/>
<path d="M149 126l-4-15m19 6-13-10m23-5-14 1" fill="none" stroke="#ed7846" stroke-width="6" stroke-linecap="round"/>
<path d="M159 87C159 66 185 67 180 86L178 94Q166 96 159 91Z" fill="url(#fur)"/>
<path d="M45 84Q32 104 36 123C40 139 119 140 137 131Q153 119 130 86" fill="url(#ear)" stroke="#ef8c51" stroke-width="2"/>
<ellipse cx="88" cy="113" rx="34" ry="22" fill="url(#fur)"/>
<path d="M48 101Q84 127 125 103L127 88H46Z" fill="#e9945b"/>
<path d="M51 99Q80 116 122 99L126 89H48Z" fill="url(#scarf)" stroke="#197a7c" stroke-width="1"/>
<path d="M78 108l10 10 15-10" fill="#3fc9bd"/>
<circle cx="90" cy="114" r="7" fill="#d67f43"/>
<circle cx="90" cy="113" r="6.5" fill="#ffc652"/>
<path d="M90 115v4" stroke="#ad6224" stroke-width="1.6"/>
<circle cx="88" cy="111" r="2.1" fill="#fffaad"/>
<!-- Ears -->
<path d="M19 56Q16 21 28 6C33 -1 53 12 65 25L55 49Z" fill="url(#ear)" stroke="#ffe4a2" stroke-width="2"/>
<path d="M27 45Q24 29 32 15Q37 11 53 29Z" fill="#fc896f"/>
<path d="M111 25Q140 -1 147 7Q158 19 155 59L121 50Z" fill="url(#ear)" stroke="#ffdf99" stroke-width="2"/>
<path d="M123 28Q139 13 143 16Q150 27 147 48Z" fill="#fb8872"/>
<!-- Cheeks and apricot cap -->
<path d="M18 55Q21 25 63 20Q88 15 112 21Q146 26 154 53C174 87 141 104 91 104C46 104 0 94 18 55Z" fill="url(#fur)" stroke="#ffdfae" stroke-width="2"/>
<path d="M18 57Q19 25 58 19Q86 13 115 20Q156 27 156 59Q133 43 114 48Q99 49 89 30Q78 48 61 48Q36 45 18 57Z" fill="url(#ear)"/>
<path d="M65 19q1 13 6 14q6 0 4-15M82 17q2 9 6 9q5 0 5-9M101 18q-2 16 3 15q5-1 7-13" fill="#e67a43"/>
<path d="M46 24q5-5 10-6" fill="none" stroke="#ffe5a6" stroke-width="3" stroke-linecap="round"/>
<path d="M17 55L9 50l7 18M154 56l10-7-6 23" fill="#ffbf70"/>
<path d="M32 72l-23-4m22 12L9 84m135-12 22-4m-23 12 23 4" fill="none" stroke="#f8c991" stroke-width="2.8" stroke-linecap="round"/>
<ellipse cx="43" cy="78" rx="10.5" ry="5.6" fill="#ffad97"/>
<ellipse cx="133" cy="78" rx="10.5" ry="5.6" fill="#ffad97"/>
<path d="M38 79l2-3m3 3 2-3m83 3 2-3m3 3 2-3" stroke="#ff826f" stroke-width="1.6" stroke-linecap="round"/>
<!-- Front paws -->
<path d="M42 129C43 118 66 115 73 129Q78 140 60 140Q38 140 42 129M103 129C106 116 129 116 134 129Q138 140 119 140Q100 140 103 129" fill="url(#fur)" stroke="#efb081" stroke-width="1.6"/>
<path d="M52 134v4m9-4v5m52-5v5m9-5v4" stroke="#e5a97f" stroke-width="2" stroke-linecap="round"/>`;
const eyes = (x,y,dx=0,dy=0) => `<g transform="translate(${x+dx} ${y+dy})">
<ellipse rx="8.5" ry="11" fill="#3d2530"/><path d="M-6 4Q0 9 6 4Q5 10 0 10Q-5 10-6 4" fill="#aa6241"/>
<circle cx="-2" cy="-4" r="3.6" fill="white"/><circle cx="4" cy="2" r="1.7" fill="#fff2d3"/></g>`;
function face(m,blink=false) {
 const eye = blink ? '<path d="M48 65q8 -9 16 0m48 0q8 -9 16 0" stroke="#46292c" stroke-width="4" fill="none" stroke-linecap="round"/>' :
 [56,120].map(x=>eyes(x,63,m=='think'?3:0,m=='think'?-4:0)).join('');
 const mouth = m=='wait'?'<path d="M80 85q8-7 16 0" stroke="#512d28" stroke-width="2.7" stroke-linecap="round" fill="none"/>':
 m=='think'?'<circle cx="88" cy="84" r="3" fill="#583334"/>' :
 ((m=='listen'||m=='talk')?'<path d="M80 78q6 24 16 0Z" fill="#582735"/><path d="M83 84Q88 81 93 84Q88 92 83 84Z" fill="#fb7a78"/>':'')+
 '<path d="M76 76q5 9 12-1q6 9 12 1M88 76v-4" fill="none" stroke="#532c2f" stroke-width="2.7" stroke-linecap="round"/>';
 return eye + mouth + '<path d="M84 69q4-1 8 0q2 2-3 5h-2q-5-3-3-5" fill="#98423a"/>';
}
const paw=`<g fill="#ffbb76" transform="rotate(-18 12 12)">
<ellipse cx="5" cy="8" rx="2.6" ry="3.5"/><ellipse cx="11" cy="5" rx="2.7" ry="3.6"/>
<ellipse cx="18" cy="7" rx="2.6" ry="3.5"/><ellipse cx="21" cy="13" rx="2.3" ry="3"/>
<path d="M5 16C7 13 10 9 13 11C20 13 21 23 15 21C8 18 1 23 5 16Z"/></g>`;
function wifi(on) {
 const color=on?'#97ead6':'#b296a2';
 return `<path d="M2 6q10-9 20 0M5.5 10q6.5-6.5 13 0M9 14q3-3 6 0" stroke="${color}" stroke-width="2" stroke-linecap="round" fill="none"/><circle cx="12" cy="17.5" r="1.6" fill="${color}"/>`+
 (!on?'<path d="M4 2l16 16" stroke="#ff996e" stroke-linecap="round" stroke-width="2.6"/>':'');
}
const mic='<rect x="8" y="2" width="8" height="13" rx="4" fill="#89f0d5"/><path d="M5 11a7 7 0 0 0 14 0M12 18v4m-3 0h6" stroke="#89f0d5" stroke-width="1.8" stroke-linecap="round" fill="none"/>';
const star=c=>`<path fill="${c}" d="M9 0Q10 8 18 9Q10 10 9 18Q8 10 0 9Q8 8 9 0Z"/>`;
let code='/* Generated from box_art.cjs, byte-ordered BGRA, no runtime decoder. */\n';
function sprite(name,w,h,content,view='0 0 '+w+' '+h) {
 const svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="${view}">${content}</svg>`;
 const res=new Resvg(svg).render();
 const px=res.pixels;
 let hex='';let last=0;
 for(let i=0;i<px.length;i+=4) {
   const a=px[i+3];
   if(!a)continue;
   const chan=k=>Math.min(255,Math.round(px[i+k]*255/a));
   const v=a*16777216+chan(0)*65536+chan(1)*256+chan(2);
   if(i/4!=last)hex+='['+(i/4)+']=';
   hex+='0x'+v.toString(16).padStart(8,'0')+',';
   last=i/4+1;
   if(last%10==0)hex+='\n';
 }
 code+=`static const uint32_t px_${name}[${w*h}] = {\n${hex}\n};\n`+
 `static const lv_image_dsc_t art_${name} = {
 .header={.magic=LV_IMAGE_HEADER_MAGIC,.cf=LV_COLOR_FORMAT_ARGB8888,.w=${w},.h=${h},.stride=${w*4}},
 .data_size=sizeof(px_${name}),.data=(const uint8_t *)px_${name}
};\n`;
}
sprite('body',192,146,body);
for(const m of ['idle','think','listen','wait']) {
 sprite(m,90,48,face(m),'43 46 90 48');
 sprite(m+'_eyes',90,48,face(m,true),'43 46 90 48');
}
sprite('small',112,84,body+face('think'),'0 0 192 146');
sprite('mini',54,46,body+face('talk'),'3 0 169 143');
sprite('mic',24,24,mic);
sprite('paw',24,24,paw);
sprite('wifi',24,21,wifi(true));sprite('down',24,21,wifi(false));
sprite('glint',16,16,star('#ffd182'),'0 0 18 18');
sprite('spark',12,12,star('#75ebdc'),'0 0 18 18');
// Twilight ridge and local accent glyphs.
sprite('ridge',320,84,`
<path d="M0 10Q42 6 107 64L216 46Q267 22 320 14V84H0" fill="#202f51"/>
<path d="M0 38Q30 29 91 56Q204 81 262 47Q291 33 320 39V84H0" fill="#2a3b61"/>
<path d="M0 59C65 36 121 67 187 54S265 38 320 55V84H0" fill="#19243F"/>
<path d="M0 74Q31 62 87 66T188 70Q242 59 320 74V84H0" fill="#141c31"/>
<g stroke="#50648a" stroke-width="1.6" stroke-linecap="round">
<path d="M23 56h8m5 0h2m221 6h7m7-4h11m-233 3h5m199-21h10M3 34h9"/></g>
<g fill="#ffce87"><circle cx="24" cy="32" r="1.5"/><circle cx="33" cy="35" r="1.2"/>
<circle cx="278" cy="34" r="1.4"/><circle cx="291" cy="30" r="1.1"/><circle cx="296" cy="31" r="1.5"/></g>`);
sprite('moon',36,36,`<circle cx="18" cy="18" r="17" fill="#ffde9a" fill-opacity=".08"/><path d="M24 6a13 13 0 1 0 6 18A13 13 0 0 1 24 6" fill="#ffdb93"/><path d="M7 17q1-6 6-8" fill="none" stroke="#fff4c8" stroke-width="2" stroke-linecap="round"/>`);
sprite('waves',28,50,`<g fill="none" stroke="#68dfd4" stroke-width="3.5" stroke-linecap="round"><path d="M4 16Q10 25 4 34"/><path d="M11 10Q23 25 11 40" opacity=".72"/><path d="M18 4Q35 25 18 46" opacity=".38"/></g>`);
sprite('waves_l',28,50,`<g transform="translate(28 0) scale(-1 1)" fill="none" stroke="#68dfd4" stroke-width="3.5" stroke-linecap="round"><path d="M4 16Q10 25 4 34"/><path d="M11 10Q23 25 11 40" opacity=".72"/><path d="M18 4Q35 25 18 46" opacity=".38"/></g>`);
fs.writeFileSync(path.join(__dirname,'main','box_art.h'),code);
