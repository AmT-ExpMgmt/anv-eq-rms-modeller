"""
anv_geomap.py - an interactive map where every pin can be picked up and moved, as many times as you like (no Streamlit import at
load time; the component is declared on first use).

Streamlit's own map (pydeck) cannot drag a pin, so this is a small Streamlit component written in plain HTML + JavaScript - no extra
package. The page is written to a folder in the temp directory the first time it is needed and served by Streamlit as a v1 component
(that kind works on every Streamlit version).

The map needs NO API KEY. It offers two free sources and a switch between them:
    Map     OpenStreetMap standard tiles (tile.openstreetmap.org): streets, building outlines, names. Attribution is shown on the map.
    Aerial  USGS The National Map, "USGSImageryOnly" (public domain US-government imagery, mostly NAIP): the buildings from above.
(CARTO's raster tiles were used before; since 2026 they need a key and show an "API key required" watermark without one.)
To use another source - for example your own licensed aerial imagery - set MAP_TILE_URL (and MAP_ATTRIBUTION, MAP_TILE_MAX_ZOOM), e.g.
    MAP_TILE_URL = "https://tiles.example.com/{z}/{x}/{y}.png"          ({s} = a-d and {r} = @2x are also understood)
It then becomes a third button, and the one shown first.

OPTIONAL - Google Maps. If GOOGLE_MAPS_API_KEY is set, two more sources appear (shown first): "Google satellite" (satellite imagery with road
labels) and "Google map" (roads). They use Google's Map Tiles API (2D tiles): the page asks Google for a session token
(POST https://tile.googleapis.com/v1/createSession) and then for tiles (GET https://tile.googleapis.com/v1/2dtiles/{z}/{x}/{y}?session=...&key=...).
Google's rules apply (see developers.google.com/maps/documentation/tile/policies): "Google Maps" and Google's copyright text, taken from Google's
viewport endpoint, are shown on the map; the tiles are used only to display the map. The key is sent to the user's browser (that is how every Google
browser key works) so it MUST be restricted in Google Cloud: HTTP referrers = your app's address, API = Map Tiles API only.

What the page sends back (a dict, kept until Python has acknowledged it, so two quick moves are never lost):
    {"sid": <session id>, "events": [{"n": 1, "event": "select", "idx": 3}, {"n": 2, "event": "move", "idx": 3, "lat": 37.78, "lon": -122.4},
                                     {"n": 3, "event": "layer", "src": "aerial"}]}

    default_sources(...)           the tile sources offered (Map, Aerial, and a custom one if configured)
    new_events(value, sid, done)   the events in a returned value that have not been handled yet, in order
    get_component()                the declared component, or None if it cannot be created here
    render(...)                    draw the map
"""
from __future__ import annotations

import hashlib
import os
import tempfile

STREETS = {"id": "streets", "label": "Map", "url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
           "attribution": "© OpenStreetMap contributors", "maxNative": 19, "maxZoom": 19}
# USGS publishes this tile cache to about 1:9,000 (web-mercator level 16); closer in, the page enlarges level-16 tiles instead of asking for
# tiles that do not exist, so the picture gets bigger but not sharper. Tile URLs are {z}/{y}/{x} (row before column) for ArcGIS caches.
AERIAL = {"id": "aerial", "label": "Aerial", "url": "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}",
          "attribution": "Imagery: USGS The National Map (NAIP, USDA)", "maxNative": 16, "maxZoom": 18}


GOOGLE_SAT = {"id": "gsat", "label": "Google satellite", "type": "google", "mapType": "satellite", "layerTypes": ["layerRoadmap"],
              "attribution": "", "maxNative": 20, "maxZoom": 20}
GOOGLE_MAP = {"id": "gmap", "label": "Google map", "type": "google", "mapType": "roadmap", "layerTypes": [],
              "attribution": "", "maxNative": 20, "maxZoom": 20}


def default_sources(custom_url: str = "", custom_attribution: str = "", custom_max_zoom="", google_key: str = "") -> list:
    """The tile sources to offer, first = shown first. A custom MAP_TILE_URL goes in front, and - only when a Google key is given - so do
    the Google ones (custom first, then Google). Nothing about Google is offered without a key."""
    out = [dict(STREETS), dict(AERIAL)]
    gk = (google_key or "").strip().strip('"').strip("'")
    if gk:
        out = [dict(GOOGLE_SAT, key=gk), dict(GOOGLE_MAP, key=gk)] + out
    url = (custom_url or "").strip()
    if url:
        try:
            mz = max(1, min(22, int(float(str(custom_max_zoom).strip() or 19))))
        except ValueError:
            mz = 19
        out.insert(0, {"id": "custom", "label": "Custom", "url": url, "attribution": (custom_attribution or "").strip(),
                       "maxNative": mz, "maxZoom": mz})
    return out

HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
html,body{margin:0;padding:0;height:100%;overflow:hidden;font-family:"Segoe UI",-apple-system,Arial,sans-serif;background:#e7ebee}
#wrap{position:relative;width:100%;height:100%;overflow:hidden;border-radius:6px}
canvas{position:absolute;left:0;top:0;touch-action:none;outline:none;cursor:grab}
.ctl{position:absolute;right:10px;top:10px;display:flex;flex-direction:column;gap:5px;z-index:5}
.ctl button{width:34px;height:34px;border:1px solid #b9c2cc;border-radius:5px;background:#fff;color:#14304D;font-size:18px;line-height:1;
  cursor:pointer;box-shadow:0 1px 3px rgba(0,0,0,.2);padding:0}
.ctl button:hover{background:#eef3f8}
.ctl button.txt{font-size:11px;font-weight:600;width:auto;padding:0 8px}
#tip{position:absolute;pointer-events:none;background:#14304D;color:#fff;font-size:12px;padding:4px 8px;border-radius:4px;display:none;
  max-width:380px;z-index:6;box-shadow:0 2px 6px rgba(0,0,0,.3)}
#readout{position:absolute;left:10px;top:10px;background:rgba(20,48,77,.92);color:#fff;font-size:12px;padding:5px 9px;border-radius:4px;display:none;z-index:6}
#scale{position:absolute;left:10px;bottom:22px;font-size:11px;color:#14304D;z-index:4;background:rgba(255,255,255,.82);padding:1px 6px 3px;border-radius:3px}
#scale div{height:5px;border:2px solid #14304D;border-top:none;margin-top:2px;box-sizing:border-box}
.seg{display:flex;flex-direction:column;margin-top:6px;align-items:stretch}
.seg button{width:auto;min-width:96px;height:28px;padding:0 9px;font-size:11px;font-weight:600;border-radius:0;text-align:center}
.seg button:first-child{border-radius:5px 5px 0 0}.seg button:last-child{border-radius:0 0 5px 5px}.seg button+button{border-top:none}
.seg button.on{background:#14304D;color:#fff;border-color:#14304D}
#notice{position:absolute;left:50%;top:10px;transform:translateX(-50%);max-width:min(560px,calc(100% - 230px));background:#fff4e5;color:#7a3e00;border:1px solid #f2b66b;
  border-radius:5px;font-size:12px;line-height:1.35;padding:7px 28px 7px 10px;z-index:7;display:none;box-shadow:0 2px 8px rgba(0,0,0,.25)}
#notice b{display:block;margin-bottom:2px}
#notice u{position:absolute;right:8px;top:5px;cursor:pointer;text-decoration:none;font-weight:700;font-size:14px}
#glogo{position:absolute;left:50%;bottom:3px;transform:translateX(-50%);font:600 12px Roboto,Arial,sans-serif;color:#fff;z-index:4;display:none;
  text-shadow:0 0 2px #000,0 0 3px #000,0 1px 3px #000;letter-spacing:.2px;pointer-events:none}
@media (max-width:760px){#hint{display:none}}
#north{position:absolute;right:10px;bottom:24px;width:26px;padding:3px 0 2px;text-align:center;font:700 11px Arial;color:#14304D;line-height:11px;z-index:4;
  background:rgba(255,255,255,.82);border-radius:4px;pointer-events:none}
#north i{display:block;width:0;height:0;margin:0 auto 1px;border-left:6px solid transparent;border-right:6px solid transparent;border-bottom:13px solid #14304D}
#attr{position:absolute;right:4px;bottom:2px;font-size:10px;color:#333;background:rgba(255,255,255,.78);padding:0 5px;border-radius:3px;z-index:4}
#hint{position:absolute;left:10px;bottom:2px;font-size:10px;color:#333;background:rgba(255,255,255,.78);padding:0 5px;border-radius:3px;z-index:4}
</style></head>
<body><div id="wrap"><canvas id="cv" tabindex="0"></canvas>
<div class="ctl"><button id="zin" title="Zoom in">+</button><button id="zout" title="Zoom out">&minus;</button>
<button id="fit" class="txt" title="Show every location">All</button><button id="selb" class="txt" title="Zoom to the selected location">Selected</button>
<div class="seg" id="seg"></div></div><div id="north"><i></i>N</div>
<div id="tip"></div><div id="readout"></div><div id="scale"></div><div id="notice"></div><div id="glogo">Google Maps</div>
<div id="hint">drag a pin to move it &middot; drag the map to pan &middot; scroll to zoom</div><div id="attr"></div></div>
<script>
(function(){
"use strict";
var TS=256, MINZ=2, MAXZ=20, R=10, HIT=15, TRAY=[44,52], TRAYBOX=[0,0,176,96];
var NICE=[5,10,20,50,100,200,500,1000,2000,2640,5280,10560,26400,52800,105600,264000,528000,1056000];
var wrap=document.getElementById('wrap'), cv=document.getElementById('cv'), ctx=cv.getContext('2d');
var tipEl=document.getElementById('tip'), roEl=document.getElementById('readout'), scEl=document.getElementById('scale'), atEl=document.getElementById('attr');
var W=600, H=560, DPR=window.devicePixelRatio||1;
var A=null, V={lat:39.8,lon:-98.6,z:4}, pins=[], sel=-1, sid=null, lastFocus=null, events=[], seq=0;
var srcs=[], cur='', prevSrc='', lastLayerArg=null, srcSig='', segEl=document.getElementById('seg'), noticeEl=document.getElementById('notice'), glogoEl=document.getElementById('glogo');
var gsess={}, gcopy={}, gAttrSig='', gAttrTimer=null, srcErr={}, srcOk={};
function notice(title,msg){noticeEl.innerHTML='<b></b><span></span><u title="Close">&times;</u>';noticeEl.firstChild.textContent=title;noticeEl.children[1].textContent=msg;
  noticeEl.children[2].onclick=function(){noticeEl.style.display='none';};noticeEl.style.display='block';}
function noNotice(){noticeEl.style.display='none';}
function S(){for(var i=0;i<srcs.length;i++)if(srcs[i].id===cur)return srcs[i];return srcs[0]||{url:'',maxNative:19,maxZoom:19,attribution:''};}
function maxZ(){return Math.min(MAXZ,S().maxZoom||MAXZ);}
function paintSeg(){
  segEl.innerHTML='';if(srcs.length<2)return;
  srcs.forEach(function(s){var b=document.createElement('button');b.textContent=s.label||s.id;b.title='Show the '+(s.label||s.id).toLowerCase()+' view';
    if(s.id===S().id)b.className='on';b.onclick=function(){chooseSrc(s.id,true);};segEl.appendChild(b);});
}
function chooseSrc(id,tell){
  if(id===cur||!srcs.some(function(s){return s.id===id;}))return;
  prevSrc=cur;cur=id;noNotice();srcErr[id]=0;
  var ns=S();if(ns.type==='google'){var gg=gsess[gKey(ns)];if(gg&&gg.state==='err')delete gsess[gKey(ns)];}      /* choosing it again is a retry */
  paintAttr();if(V.z>maxZ())V.z=maxZ();paintSeg();redraw();
  if(tell)emit({event:'layer',src:id});
}
function paintAttr(){
  var s=S(),g=s.type==='google';
  glogoEl.style.display=g?'block':'none';
  atEl.textContent=g?(gcopy[gKey(s)]||''):(s.attribution||'');
}

/* ---- Google Map Tiles API: a session token first, then tiles; the copyright text comes from the viewport endpoint ---- */
function gKey(s){return (s.mapType||'')+'|'+(s.layerTypes||[]).join(',');}
function gMessage(r,j){var e=(j&&j.error)||{};return (e.message||('HTTP '+r.status))+(e.status?' ('+e.status+')':'');}
function gFail(s,why){
  var g=gsess[gKey(s)];if(g){g.state='err';g.err=why;}
  if(cur!==s.id)return;                                            /* the user already moved on */
  var back=(prevSrc&&prevSrc!==s.id&&srcs.some(function(x){return x.id===prevSrc&&x.type!=='google';}))?prevSrc:((srcs.filter(function(x){return x.type!=='google';})[0]||{}).id||'');
  var lab=((srcs.filter(function(x){return x.id===back;})[0])||{}).label||'other';
  if(back)chooseSrc(back,true);                                    /* chooseSrc clears any notice, so the message goes up afterwards */
  notice('Google map could not be loaded',why+(back?'  \u2014 showing the '+lab+' view instead.':''));
}
function gSession(s){
  var k=gKey(s),g=gsess[k];if(g)return g;
  var sk='anv_gsess:'+k+':'+String(s.key||'').slice(-6);
  try{var c=JSON.parse(localStorage.getItem(sk)||'null');if(c&&c.token&&c.exp>Date.now()+6*3600*1000){return gsess[k]={state:'ok',token:c.token};}}catch(_){}
  g=gsess[k]={state:'pending'};
  var body={mapType:s.mapType,language:'en-US',region:'US'};if((s.layerTypes||[]).length)body.layerTypes=s.layerTypes;
  fetch('https://tile.googleapis.com/v1/createSession?key='+encodeURIComponent(s.key),{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
    .then(function(r){return r.json().catch(function(){return null;}).then(function(j){return {r:r,j:j};});})
    .then(function(o){
      if(o.r.ok&&o.j&&o.j.session){g.state='ok';g.token=o.j.session;
        try{localStorage.setItem(sk,JSON.stringify({token:g.token,exp:(Number(o.j.expiry)||0)*1000||Date.now()+7*24*3600*1000}));}catch(_){}
        redraw();}
      else gFail(s,gMessage(o.r,o.j));})
    .catch(function(e){gFail(s,'Google could not be reached ('+(e&&e.message||'network error')+'). Is tile.googleapis.com blocked?');});
  return g;
}
function gViewport(){
  var s=S();if(s.type!=='google')return;var g=gsess[gKey(s)];if(!g||g.state!=='ok')return;
  var tl=fromScreen(0,0),br=fromScreen(W,H),z=Math.max(0,Math.min(22,Math.round(V.z)));
  var sig=gKey(s)+'|'+z+'|'+tl[0].toFixed(2)+'|'+tl[1].toFixed(2)+'|'+br[0].toFixed(2)+'|'+br[1].toFixed(2);
  if(sig===gAttrSig)return;gAttrSig=sig;
  clearTimeout(gAttrTimer);
  gAttrTimer=setTimeout(function(){
    fetch('https://tile.googleapis.com/tile/v1/viewport?session='+encodeURIComponent(g.token)+'&key='+encodeURIComponent(s.key)+'&zoom='+z+
      '&north='+tl[0].toFixed(6)+'&south='+br[0].toFixed(6)+'&east='+br[1].toFixed(6)+'&west='+tl[1].toFixed(6))
      .then(function(r){return r.json();}).then(function(j){if(j&&j.copyright){gcopy[gKey(s)]=j.copyright;if(S().id===s.id)atEl.textContent=j.copyright;}}).catch(function(){});
  },600);
}
var sized=false, tiles=new Map(), drag=null, dragNow=null, pan=null, pointers=new Map(), pinch=null, queued=false, edge=null, lastXY=[0,0];

function post(type,data){var m={isStreamlitMessage:true,type:type};for(var k in data)m[k]=data[k];window.parent.postMessage(m,"*");}
function setHeight(h){post("streamlit:setFrameHeight",{height:h});}
function sendValue(){post("streamlit:setComponentValue",{value:{sid:sid,events:events.slice()},dataType:"json"});}
function emit(ev){ev.n=++seq;events.push(ev);if(events.length>60)events.shift();sendValue();}

/* ---- web mercator (256 px tiles) ---- */
function project(lat,lon,z){var s=TS*Math.pow(2,z),sn=Math.sin(lat*Math.PI/180);return [(lon+180)/360*s,(0.5-Math.log((1+sn)/(1-sn))/(4*Math.PI))*s];}
function unproject(x,y,z){var s=TS*Math.pow(2,z),n=Math.PI-2*Math.PI*y/s;return [180/Math.PI*Math.atan(0.5*(Math.exp(n)-Math.exp(-n))),x/s*360-180];}
function toScreen(lat,lon){var p=project(lat,lon,V.z),c=project(V.lat,V.lon,V.z);return [W/2+(p[0]-c[0]),H/2+(p[1]-c[1])];}
function fromScreen(x,y){var c=project(V.lat,V.lon,V.z);return unproject(c[0]+(x-W/2),c[1]+(y-H/2),V.z);}
function clamp(v,a,b){return Math.max(a,Math.min(b,v));}
function hav_ft(a,b,c,d){var r=6371008.8,p1=a*Math.PI/180,p2=c*Math.PI/180,dp=p2-p1,dl=(d-b)*Math.PI/180;
  var h=Math.sin(dp/2)*Math.sin(dp/2)+Math.cos(p1)*Math.cos(p2)*Math.sin(dl/2)*Math.sin(dl/2);return 2*r*Math.asin(Math.min(1,Math.sqrt(h)))*3.280839895;}
function fmtDist(ft){return ft<2640?Math.round(ft).toLocaleString()+' ft':(ft/5280).toFixed(1)+' mi';}
function r7(v){return Math.round(v*1e7)/1e7;}

/* ---- views ---- */
function fit(list){
  if(!list.length){V={lat:39.8,lon:-98.6,z:4};return;}
  var x0=1e18,x1=-1e18,y0=1e18,y1=-1e18;
  list.forEach(function(p){var q=project(p.lat,p.lon,0);x0=Math.min(x0,q[0]);x1=Math.max(x1,q[0]);y0=Math.min(y0,q[1]);y1=Math.max(y1,q[1]);});
  var c=unproject((x0+x1)/2,(y0+y1)/2,0);
  for(var z=Math.min(18,maxZ());z>=MINZ;z-=0.25){var s=Math.pow(2,z);if((x1-x0)*s<=W-150&&(y1-y0)*s<=H-150){V={lat:c[0],lon:c[1],z:z};return;}}
  V={lat:c[0],lon:c[1],z:MINZ};
}
function located(){return pins.filter(function(p){return p.has;});}
function selPin(){for(var i=0;i<pins.length;i++)if(pins[i].idx===sel&&pins[i].has)return pins[i];return null;}
function focus(mode){
  var p=selPin();
  if(mode==='selected'&&p){V={lat:p.lat,lon:p.lon,z:Math.min(19,maxZ())};return;}
  if(mode==='visible'){ if(p){var s=toScreen(p.lat,p.lon);if(s[0]<30||s[0]>W-30||s[1]<30||s[1]>H-30){V.lat=p.lat;V.lon=p.lon;}} return;}
  fit(located());
}
function zoomAt(x,y,dz){
  var nz=clamp(V.z+dz,MINZ,maxZ());if(nz===V.z)return;
  var ll=fromScreen(x,y);V.z=nz;var p=project(ll[0],ll[1],V.z),n=unproject(p[0]-(x-W/2),p[1]-(y-H/2),V.z);V.lat=clamp(n[0],-84,84);V.lon=n[1];redraw();
}

/* ---- tiles ---- */
function tkey(z,x,y){return cur+'|'+z+'/'+x+'/'+y;}
function getTile(z,x,y){
  var k=tkey(z,x,y),t=tiles.get(k);if(t)return t;
  var src=S(),u;
  if(src.type==='google'){
    var g=gSession(src);if(g.state!=='ok')return {ok:false,pending:true};          /* not cached: asked again once the session exists */
    u='https://tile.googleapis.com/v1/2dtiles/'+z+'/'+x+'/'+y+'?session='+encodeURIComponent(g.token)+'&key='+encodeURIComponent(src.key);
  } else u=(src.url||'').split('{z}').join(z).split('{x}').join(x).split('{y}').join(y).split('{s}').join('abcd'.charAt((x+y)%4)).split('{r}').join(DPR>1.5?'@2x':'');
  t={img:new Image(),ok:false};var sid0=src.id;
  t.img.referrerPolicy='origin';          /* the tile servers want to see which site is asking (OpenStreetMap requires a Referer; Google checks key restrictions) */
  t.img.onload=function(){t.ok=true;srcOk[sid0]=true;redraw();};
  t.img.onerror=function(){t.bad=true;srcErr[sid0]=(srcErr[sid0]||0)+1;
    if(srcErr[sid0]===8&&!srcOk[sid0]&&cur===sid0){                /* eight tiles in a row refused and none ever shown */
      var s0=S();
      if(s0.type==='google')gFail(s0,'Google is refusing the map tiles. Check that the Map Tiles API is enabled for this key and that its HTTP-referrer restriction allows this site.');
      else{var host='the tile server';try{host=new URL((s0.url||'').split('{z}').join(0).split('{x}').join(0).split('{y}').join(0).split('{s}').join('a').split('{r}').join('')).hostname;}catch(_){}
        notice('Map tiles are not loading','Your browser could not fetch tiles for the '+(s0.label||'map')+' view. A network or proxy may be blocking '+host+'. The pins and controls still work.');}
    }};
  t.img.src=u;
  tiles.set(k,t);
  if(tiles.size>600){var n=0;for(var kk of tiles.keys()){tiles.delete(kk);if(++n>100)break;}}
  return t;
}
function drawTiles(){
  var tz=clamp(Math.floor(V.z+1e-6),0,Math.min(MAXZ,S().maxNative||19)),scale=Math.pow(2,V.z-tz),c=project(V.lat,V.lon,tz),ts=TS*scale,n=Math.pow(2,tz);
  var x0=Math.floor((c[0]-W/2/scale)/TS),x1=Math.floor((c[0]+W/2/scale)/TS),y0=Math.floor((c[1]-H/2/scale)/TS),y1=Math.floor((c[1]+H/2/scale)/TS);
  for(var ty=y0;ty<=y1;ty++){if(ty<0||ty>=n)continue;
    for(var tx=x0;tx<=x1;tx++){
      var wx=((tx%n)+n)%n,sx=Math.floor(W/2+(tx*TS-c[0])*scale),sy=Math.floor(H/2+(ty*TS-c[1])*scale),sz=Math.ceil(ts)+1;
      var t=getTile(tz,wx,ty);
      if(t.ok){ctx.drawImage(t.img,sx,sy,sz,sz);continue;}
      for(var k=1;k<=3&&tz-k>=0;k++){var px=wx>>k,py=ty>>k,pt=tiles.get(tkey(tz-k,px,py));
        if(pt&&pt.ok){var f=Math.pow(2,k),ss=TS/f;ctx.drawImage(pt.img,(wx-(px<<k))*ss,(ty-(py<<k))*ss,ss,ss,sx,sy,sz,sz);break;}}
    }}
}

/* ---- pins ---- */
function pos(p){return (dragNow&&dragNow.idx===p.idx)?[dragNow.lat,dragNow.lon]:[p.lat,p.lon];}
function rgb(c,a){return 'rgba('+c[0]+','+c[1]+','+c[2]+','+(a==null?1:a)+')';}
function drawPin(x,y,p,big){
  var r=R+(big?3:0);
  ctx.beginPath();ctx.arc(x,y,r,0,6.2832);ctx.fillStyle=rgb(p.col,0.95);ctx.fill();ctx.lineWidth=2.5;ctx.strokeStyle='#fff';ctx.stroke();
  ctx.fillStyle='#fff';ctx.strokeStyle='rgba(0,0,0,.55)';ctx.lineWidth=2.5;ctx.font='bold 10px Arial';ctx.textAlign='center';ctx.textBaseline='middle';
  var t=String(p.num);ctx.strokeText(t,x,y+0.5);ctx.fillText(t,x,y+0.5);
}
function drawPins(){
  pins.forEach(function(p){ if(!p.has||!p.moved||p.olat==null)return;
    var a=toScreen(p.olat,p.olon),b=toScreen.apply(null,pos(p));
    ctx.beginPath();ctx.moveTo(a[0],a[1]);ctx.lineTo(b[0],b[1]);ctx.lineWidth=2;ctx.strokeStyle='rgba(37,99,235,.8)';ctx.setLineDash([5,4]);ctx.stroke();ctx.setLineDash([]);
    ctx.beginPath();ctx.arc(a[0],a[1],6,0,6.2832);ctx.lineWidth=2;ctx.strokeStyle='rgba(90,90,90,.9)';ctx.fillStyle='rgba(255,255,255,.6)';ctx.fill();ctx.stroke();});
  var list=pins.filter(function(p){return p.has;}).sort(function(a,b){return (a.idx===sel)-(b.idx===sel);});
  list.forEach(function(p){var q=pos(p),s=toScreen(q[0],q[1]);if(s[0]<-30||s[0]>W+30||s[1]<-30||s[1]>H+30)return;
    var isDrag=dragNow&&dragNow.idx===p.idx;
    if(p.idx===sel){ctx.beginPath();ctx.arc(s[0],s[1],R+6,0,6.2832);ctx.lineWidth=3;ctx.strokeStyle='#EA580C';ctx.stroke();}
    drawPin(s[0],s[1],p,isDrag);
    if(isDrag){ctx.lineWidth=1;ctx.strokeStyle='rgba(20,48,77,.55)';ctx.beginPath();ctx.moveTo(s[0]-30,s[1]);ctx.lineTo(s[0]-R-6,s[1]);ctx.moveTo(s[0]+R+6,s[1]);ctx.lineTo(s[0]+30,s[1]);
      ctx.moveTo(s[0],s[1]-30);ctx.lineTo(s[0],s[1]-R-6);ctx.moveTo(s[0],s[1]+R+6);ctx.lineTo(s[0],s[1]+30);ctx.stroke();}
  });
  /* the selected location has no coordinates yet: a pin waits in the corner to be dragged onto the map */
  var sp=null;for(var i=0;i<pins.length;i++)if(pins[i].idx===sel)sp=pins[i];
  if(sp&&!sp.has){
    if(dragNow&&dragNow.idx===sp.idx){var s2=toScreen(dragNow.lat,dragNow.lon);ctx.beginPath();ctx.arc(s2[0],s2[1],R+6,0,6.2832);ctx.lineWidth=3;ctx.strokeStyle='#EA580C';ctx.stroke();drawPin(s2[0],s2[1],sp,true);}
    ctx.fillStyle='rgba(255,255,255,.92)';ctx.strokeStyle='#EA580C';ctx.lineWidth=1.5;ctx.setLineDash([6,4]);
    ctx.fillRect(TRAYBOX[0]+8,TRAYBOX[1]+8,TRAYBOX[2],TRAYBOX[3]-8);ctx.strokeRect(TRAYBOX[0]+8,TRAYBOX[1]+8,TRAYBOX[2],TRAYBOX[3]-8);ctx.setLineDash([]);
    if(!(dragNow&&dragNow.idx===sp.idx))drawPin(TRAY[0]+8,TRAY[1],sp,false);
    ctx.fillStyle='#14304D';ctx.font='11px Arial';ctx.textAlign='left';ctx.textBaseline='top';
    ctx.fillText('No coordinates yet',TRAY[0]+26,TRAY[1]-14);ctx.fillText('Drag the pin onto',TRAY[0]+26,TRAY[1]);ctx.fillText('the building',TRAY[0]+26,TRAY[1]+13);
  }
}
function drawScale(){
  var mpp=156543.03392*Math.cos(V.lat*Math.PI/180)/Math.pow(2,V.z),ftpp=mpp*3.280839895,best=NICE[0];
  for(var i=0;i<NICE.length;i++){if(NICE[i]/ftpp<=130)best=NICE[i];}
  var w=Math.max(20,Math.round(best/ftpp));
  scEl.innerHTML='<span>'+(best>=5280?(best/5280)+' mi':best.toLocaleString()+' ft')+'</span><div style="width:'+w+'px"></div>';
}
var nDraw=0;
function draw(){
  if(!A)return;nDraw++;
  ctx.setTransform(DPR,0,0,DPR,0,0);ctx.fillStyle='#e7ebee';ctx.fillRect(0,0,W,H);
  drawTiles();drawPins();drawScale();gViewport();
}
function redraw(){if(queued)return;queued=true;requestAnimationFrame(function(){queued=false;draw();});}

/* ---- picking things up ---- */
function hit(x,y){
  var sp=null;for(var i=0;i<pins.length;i++)if(pins[i].idx===sel)sp=pins[i];
  if(sp&&!sp.has&&Math.hypot(x-(TRAY[0]+8),y-TRAY[1])<=HIT)return {idx:sp.idx,tray:true};
  var best=null,bd=1e9;
  pins.forEach(function(p){if(!p.has)return;var s=toScreen(p.lat,p.lon),d=Math.hypot(x-s[0],y-s[1]);if(d<=HIT&&(d<bd||(p.idx===sel&&d<=bd+4))){bd=d;best=p;}});
  return best?{idx:best.idx,tray:false}:null;
}
function xy(e){var r=cv.getBoundingClientRect();return [e.clientX-r.left,e.clientY-r.top];}
function readout(){
  if(!dragNow){roEl.style.display='none';return;}
  var p=null;pins.forEach(function(q){if(q.idx===dragNow.idx)p=q;});
  var t=dragNow.lat.toFixed(6)+', '+dragNow.lon.toFixed(6);
  if(p&&p.olat!=null)t+='  \u00b7  '+fmtDist(hav_ft(p.olat,p.olon,dragNow.lat,dragNow.lon))+' from the geocoded point';
  roEl.textContent=t;roEl.style.display='block';
}
function stopEdge(){if(edge){clearInterval(edge);edge=null;}}
function startEdge(){
  if(edge)return;
  edge=setInterval(function(){
    if(!drag||!drag.moved){stopEdge();return;}
    var x=lastXY[0],y=lastXY[1],m=34,dx=0,dy=0;
    if(x<m)dx=-(m-x);else if(x>W-m)dx=x-(W-m);if(y<m)dy=-(m-y);else if(y>H-m)dy=y-(H-m);
    if(!dx&&!dy)return;
    var c=project(V.lat,V.lon,V.z),n=unproject(c[0]+dx*0.6,c[1]+dy*0.6,V.z);V.lat=clamp(n[0],-84,84);V.lon=n[1];
    var ll=fromScreen(x,y);dragNow={idx:drag.idx,lat:ll[0],lon:ll[1]};readout();redraw();
  },30);
}
function cancelDrag(){drag=null;dragNow=null;pan=null;stopEdge();roEl.style.display='none';cv.style.cursor='grab';redraw();}

cv.addEventListener('pointerdown',function(e){
  var q=xy(e);cv.focus();try{cv.setPointerCapture(e.pointerId);}catch(_){}
  pointers.set(e.pointerId,{x:q[0],y:q[1]});tipEl.style.display='none';
  if(pointers.size===2){drag=null;dragNow=null;pan=null;stopEdge();var a=Array.from(pointers.values());pinch={d:Math.hypot(a[0].x-a[1].x,a[0].y-a[1].y)||1,mx:(a[0].x+a[1].x)/2,my:(a[0].y+a[1].y)/2};return;}
  lastXY=q;var h=hit(q[0],q[1]);
  if(h){drag={idx:h.idx,tray:h.tray,sx:q[0],sy:q[1],moved:false};cv.style.cursor='grabbing';}
  else{pan={sx:q[0],sy:q[1],lat:V.lat,lon:V.lon,moved:false};cv.style.cursor='grabbing';}
});
cv.addEventListener('pointermove',function(e){
  var q=xy(e);lastXY=q;
  if(pointers.has(e.pointerId))pointers.set(e.pointerId,{x:q[0],y:q[1]});
  if(pinch&&pointers.size>=2){var a=Array.from(pointers.values()),d=Math.hypot(a[0].x-a[1].x,a[0].y-a[1].y)||1,mx=(a[0].x+a[1].x)/2,my=(a[0].y+a[1].y)/2;
    zoomAt(mx,my,Math.log(d/pinch.d)/Math.LN2);var c=project(V.lat,V.lon,V.z),n=unproject(c[0]-(mx-pinch.mx),c[1]-(my-pinch.my),V.z);V.lat=clamp(n[0],-84,84);V.lon=n[1];
    pinch={d:d,mx:mx,my:my};redraw();return;}
  if(drag){
    if(!drag.moved&&Math.hypot(q[0]-drag.sx,q[1]-drag.sy)<4)return;
    drag.moved=true;var ll=fromScreen(q[0],q[1]);dragNow={idx:drag.idx,lat:ll[0],lon:ll[1]};readout();startEdge();redraw();return;}
  if(pan){var dx=q[0]-pan.sx,dy=q[1]-pan.sy;if(Math.abs(dx)+Math.abs(dy)>2)pan.moved=true;
    var c=project(pan.lat,pan.lon,V.z),n=unproject(c[0]-dx,c[1]-dy,V.z);V.lat=clamp(n[0],-84,84);V.lon=n[1];redraw();return;}
  var h=hit(q[0],q[1]);
  if(h&&!h.tray){var p=null;pins.forEach(function(z){if(z.idx===h.idx)p=z;});cv.style.cursor='grab';
    tipEl.textContent=p?p.label:'';tipEl.style.display=p?'block':'none';tipEl.style.left=Math.min(q[0]+14,W-200)+'px';tipEl.style.top=(q[1]+14)+'px';}
  else{cv.style.cursor=h?'grab':'grab';tipEl.style.display='none';}
});
function up(e){
  var q=xy(e);pointers.delete(e.pointerId);
  if(pinch){if(pointers.size<2)pinch=null;return;}
  if(drag){
    var d=drag,dn=dragNow;drag=null;dragNow=null;stopEdge();roEl.style.display='none';cv.style.cursor='grab';
    if(!d.moved){ if(!d.tray)emit({event:'select',idx:d.idx}); }
    else if(dn){
      var inTray=d.tray&&q[0]<TRAYBOX[2]+8&&q[1]<TRAYBOX[3]+8;
      if(!inTray&&q[0]>=0&&q[0]<=W&&q[1]>=0&&q[1]<=H){
        var lat=r7(dn.lat),lon=r7(dn.lon);
        pins.forEach(function(p){if(p.idx===d.idx){p.lat=lat;p.lon=lon;p.has=true;p.moved=true;}});   /* shown at once; Python confirms on the next draw */
        emit({event:'move',idx:d.idx,lat:lat,lon:lon});
      }
    }
    redraw();return;}
  if(pan){pan=null;cv.style.cursor='grab';}
}
cv.addEventListener('pointerup',up);
cv.addEventListener('pointercancel',function(e){pointers.delete(e.pointerId);pinch=null;cancelDrag();});
cv.addEventListener('wheel',function(e){e.preventDefault();var q=xy(e);zoomAt(q[0],q[1],clamp(-e.deltaY*(e.deltaMode===1?0.05:0.0022),-1,1));},{passive:false});
cv.addEventListener('dblclick',function(e){var q=xy(e);if(!hit(q[0],q[1]))zoomAt(q[0],q[1],1);});
cv.addEventListener('keydown',function(e){if(e.key==='Escape')cancelDrag();});
document.getElementById('zin').onclick=function(){zoomAt(W/2,H/2,1);};
document.getElementById('zout').onclick=function(){zoomAt(W/2,H/2,-1);};
document.getElementById('fit').onclick=function(){fit(located());redraw();};
document.getElementById('selb').onclick=function(){if(selPin())focus('selected');else fit(located());redraw();};

/* ---- talking to Streamlit ---- */
function sizeIt(){W=Math.max(200,wrap.clientWidth);DPR=window.devicePixelRatio||1;cv.width=Math.round(W*DPR);cv.height=Math.round(H*DPR);cv.style.width=W+'px';cv.style.height=H+'px';}
function onRender(args){
  A=args;
  if(args.sid!==sid){sid=args.sid;events=[];seq=0;}
  var ack=args.ack||0;events=events.filter(function(ev){return ev.n>ack;});
  var h=args.height||560;if(h!==H||!sized){H=h;setHeight(H);sizeIt();sized=true;}
  var sig=JSON.stringify(args.sources||[]);
  if(sig!==srcSig){srcSig=sig;srcs=args.sources||[];if(!srcs.some(function(s){return s.id===cur;}))cur=(srcs[0]||{}).id||'';paintSeg();}
  if(args.layer&&args.layer!==lastLayerArg){lastLayerArg=args.layer;chooseSrc(args.layer,false);}
  paintAttr();
  pins=(args.pins||[]).map(function(p){return p;});sel=(args.sel==null?-1:args.sel);
  events.forEach(function(ev){ if(ev.event==='layer')chooseSrc(ev.src,false); });                 /* a switch Python has not seen yet is kept */
  events.forEach(function(ev){ if(ev.event==='move'){pins.forEach(function(p){if(p.idx===ev.idx){p.lat=ev.lat;p.lon=ev.lon;p.has=true;p.moved=true;}});} });   /* moves Python has not seen yet stay where you put them */
  if(args.focus_token!==lastFocus){lastFocus=args.focus_token;focus(args.focus||'fit');}
  draw();
}
window.addEventListener('message',function(e){var d=e.data||{};if(d.type==='streamlit:render')onRender(d.args||{});});
if(window.ResizeObserver)new ResizeObserver(function(){if(A){sizeIt();redraw();}}).observe(wrap);
window.__anvmap={mid:Math.random(),draws:function(){return nDraw;},queued:function(){return queued;},source:function(){return cur;},sessions:function(){return JSON.parse(JSON.stringify(gsess));},notice:function(){return noticeEl.style.display==='block'?noticeEl.textContent:'';},view:function(){return V;},toScreen:toScreen,fromScreen:fromScreen,pins:function(){return pins;},events:function(){return events;},ready:function(){return !!A;}};
post("streamlit:componentReady",{apiVersion:1});
setHeight(H);
})();
</script></body></html>
"""

_COMPONENT = None
_TRIED = False


def _write_dir() -> str:
    """The folder Streamlit serves the page from. Named after the page's hash, so an edited page never meets a stale copy."""
    tag = hashlib.md5(HTML.encode("utf-8")).hexdigest()[:10]
    for base in (tempfile.gettempdir(), os.path.expanduser("~"), os.getcwd()):
        try:
            d = os.path.join(base, f"anv_geomap_{tag}")
            os.makedirs(d, exist_ok=True)
            f = os.path.join(d, "index.html")
            if not os.path.exists(f) or open(f, encoding="utf-8").read() != HTML:
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(HTML)
            return d
        except OSError:
            continue
    raise OSError("no writable folder for the map page")


def get_component():
    """The declared component, or None when it cannot be created (the caller then falls back to a map that can only select)."""
    global _COMPONENT, _TRIED
    if os.environ.get("ANV_DISABLE_MAP", "").strip().lower() in ("1", "true", "yes"):
        return None                                                    # a switch for testing / for a locked-down network
    if _COMPONENT is not None or _TRIED:
        return _COMPONENT
    _TRIED = True
    try:
        import streamlit.components.v1 as components
        _COMPONENT = components.declare_component("anv_geomap", path=_write_dir())
    except Exception:                                                  # noqa: BLE001
        _COMPONENT = None
    return _COMPONENT


def new_events(value, sid, done: int = 0) -> list:
    """The events in the value the map last sent that Python has not handled yet (n > done), oldest first. A value from an earlier
    session of the map (another sid) is ignored."""
    if not isinstance(value, dict) or value.get("sid") != sid:
        return []
    out = []
    for e in value.get("events") or []:
        if isinstance(e, dict) and isinstance(e.get("n"), (int, float)) and e["n"] > done and e.get("event") in ("select", "move", "layer"):
            try:
                if e["event"] == "layer":
                    e = dict(e, n=int(e["n"]), src=str(e.get("src") or ""))
                else:
                    e = dict(e, n=int(e["n"]), idx=int(e.get("idx")))
            except (TypeError, ValueError):
                continue
            out.append(e)
    return sorted(out, key=lambda e: e["n"])


def render(comp, *, key: str, sid: str, ack: int, pins: list, sel: int, focus_token: int, focus: str, height: int,
           sources: list, layer: str = ""):
    """Draw the map. pins = [{idx, num, has, lat, lon, col:[r,g,b], sent, moved, olat, olon, label}]; sel = the selected location;
    focus = 'fit' | 'selected' | 'visible', applied whenever focus_token changes; sources = default_sources(); layer = the source id
    to show (the page also lets the user switch, and reports it back as a 'layer' event)."""
    ids = [x["id"] for x in sources]
    layer = layer if layer in ids else (ids[0] if ids else "")
    return comp(sid=sid, ack=int(ack), pins=pins, sel=int(sel), focus_token=int(focus_token), focus=focus, height=int(height),
                sources=sources, layer=layer, key=key, default=None)
