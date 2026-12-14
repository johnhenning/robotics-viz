"use strict";

// All geometry is in metres. No camera history or wall clock: scrubbing to a
// recorded tick must show the same scene as stepping the simulation to it.
function drawRoad(canvas, frame, flat, layers) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h || !frame.road) return;
  const c = canvas.getContext("2d");
  const ratio = Math.min(3, window.devicePixelRatio || 1);
  if (canvas.width !== Math.round(w * ratio)) canvas.width = Math.round(w * ratio);
  if (canvas.height !== Math.round(h * ratio)) canvas.height = Math.round(h * ratio);
  c.save();
  c.setTransform(ratio, 0, 0, ratio, 0, 0);
  c.lineJoin = "round";
  c.lineCap = "round";
  c.setLineDash([]);

  const road = frame.road;
  const {layout, sensor, path, goal_x} = road;
  const mode = layout?.scenario ?? road.mode;
  const offset = layout?.offset ?? 0, lane = layout?.lane ?? 3.6, lanes = layout?.lanes ?? 3;
  const arm = s => layout?.junction !== (s > 0 ? "T-south" : "T-north");
  const ego = sensor ? {
    x: sensor.pose[0], y: sensor.pose[1], yaw: sensor.pose[2], speed: sensor.speed,
    length: 4.5, width: 1.85, kind: "ego", sigma: sensor.sigma,
  } : road.ego;
  // Class templates and measured velocities only. True actor identities, poses
  // and shapes are reserved for the optional evaluation outlines below.
  const actors = sensor ? sensor.tracks.map(a => {
    const [length, width] = a.kind === "person" ? [.56,.56] : a.kind === "truck" ? [8,2.3] : [4.4,1.8];
    return {...a, length, width, yaw: Math.atan2(a.vy,a.vx), speed: Math.hypot(a.vx,a.vy)};
  }) : road.actors;
  const signal = sensor ? sensor.signal : road.signal;
  const focused = a => sensor && layers.focus && layers.focus === a.id;
  const city = mode === "city", urban = city || mode === "crosswalk";
  const merge = mode === "merge", compact = w < 520;
  const clamp = t => Math.min(1, Math.max(0, t));
  const rampStart = layout?.ramp_start ?? 35, rampEnd = layout?.ramp_end ?? 110;
  const ramp = x => {
    const t = clamp((x - rampStart) / (rampEnd - rampStart));
    return lane * (-2 + t * t * (3 - 2 * t));
  };
  // In town frame both the junction and the car, zooming in as it approaches.
  // On open roads keep a fixed lead distance, independent of lateral steering.
  const approach = ego.x - offset;
  const cx = urban ? offset + approach / 2 - 3.5 * Math.tanh(approach / 12) : ego.x + (compact ? 7 : 10);
  const cy = urban ? 0 : ((merge ? ramp(ego.x) : -lane) + (lanes - 2) * lane) / 2;
  const angle = flat ? 0 : urban ? .36 : .29;
  const cos = Math.cos(angle), sin = Math.sin(angle);
  const pitch = flat ? 1 : .64, elevation = Math.sqrt(1 - pitch * pitch);
  const span = urban ? Math.max(32, Math.abs(approach) + 17) : compact ? 49 : 64;
  const scale = Math.min(w / span, h / (urban ? (flat ? 25 : 19 + .32 * Math.abs(cx-offset)) : flat ? 22 : 23));
  const X = (x,y) => w / 2 + scale * ((x - cx) * cos - (y - cy) * sin);
  const Y = (x,y,z = 0) => h * .51 - scale * (pitch * ((x - cx) * sin + (y - cy) * cos) + z * elevation);
  const project = (x,y,z) => [X(x,y),Y(x,y,z)];
  const across = (w * cos + h * sin / pitch) / (2 * scale) + 8;
  const depth = (h * cos / pitch + w * sin) / (2 * scale) + 8;
  const west = cx - across, east = cx + across;
  const inside = (x,y,r) => Math.abs(X(x,y) - w/2) < w/2 + r*scale && Math.abs(Y(x,y) - h/2) < h/2 + r*scale;
  const hash = n => {
    const t = Math.sin(31.718 * n + 17.125) * 8147;
    return t - Math.floor(t);
  };
  const colorIndex = id => {
    let n = 0;
    for (const ch of id) n = (31*n + ch.charCodeAt(0)) >>> 0;
    return n;
  };

  // Floor primitives use an affine canvas transform. Extruded faces and
  // billboards use screen pixels so their outlines stay legible when zoomed out.
  function floor() {
    c.setTransform(ratio*scale*cos, -ratio*scale*pitch*sin,
      -ratio*scale*sin, -ratio*scale*pitch*cos, ratio*X(0,0), ratio*Y(0,0));
  }
  function screen() { c.setTransform(ratio,0,0,ratio,0,0); }
  function rect(x,y,a,b,color) {
    c.fillStyle = color;
    c.fillRect(x,y,a,b);
  }
  function poly(points, color, edge, width = 1) {
    c.beginPath();
    for (const [x,y] of points) c.lineTo(x,y);
    if (color) {
      c.closePath();
      c.fillStyle = color;
      c.fill();
    }
    if (edge) {
      c.strokeStyle = edge;
      c.lineWidth = width;
      c.stroke();
    }
  }
  const stroke = (pts,color,lineWidth) => poly(pts,null,color,lineWidth);
  function disk(x,y,r,color,sy = 1) {
    c.fillStyle = color;
    c.beginPath();
    c.ellipse(x,y,r,r*sy,0,0,Math.PI*2);
    c.fill();
  }
  function box(x,y,a,b) { return [[x,y],[x+a,y],[x+a,y+b],[x,y+b]]; }
  function prism(bottom, top, roof, face, side, edge) {
    if (!flat) {
      for (let i=0; i<top.length; i++) {
        const j = (i+1)%top.length;
        if (bottom[i][0] < bottom[j][0])
          poly([bottom[i],bottom[j],top[j],top[i]],i%2 ? side : face);
      }
    }
    poly(top,roof,edge,.7);
  }
  function slab(x,y,a,b,base,height,roof,face,side,edge) {
    const corners = box(x,y,a,b);
    prism(corners.map(([u,v]) => project(u,v,base)), corners.map(([u,v]) => project(u,v,height)),
      roof,face,side,edge);
  }

  const asphalt = "#435366", paint = "#e0e8e9", yellow = "#f5c677";
  function arrow(x,y,heading) {
    c.save();
    c.translate(x,y);
    c.rotate(heading);
    poly([[-1.4,-.1],[.35,-.1],[.08,-.47],[.4,-.47],[1.28,0],[.4,.47],[.08,.47],[.35,.1],[-1.4,.1]],"#f4f7fb9c");
    c.restore();
  }
  function zebra(x,y,vertical) {
    c.save();
    c.translate(x,y);
    if (vertical) c.rotate(Math.PI / 2);
    c.scale(1,lane/3.6);
    for (let i=-4; i<=4; i++) rect(-1.5, .75*i-.225,3,.45,paint);
    for (const side of [-1,1]) {
      rect(-1.05, side*3.93-.29, 2.1,.58,"#ecb55e");
      for (let j=-4; j<=4; j++) rect(j*.22-.055,side*3.93-.11,.11,.22,"#b48042");
    }
    c.restore();
  }
  function street(extent, vertical) {
    for (const s of [-1,1]) {
      if (vertical && !arm(s)) continue;
      const start = vertical ? lane : 0;
      const width = lane + 3.5;
      rect(s*start,-width,s*(extent-start),2*width,"#586e7f");
      for (let i=0; i<extent; i+=1.8)
        for (const k of [-1,1])
          rect(s*(start+i),k*(lane+.05),1.77*s,k*3.4,"#8295a0");
      rect(s*start,-lane-.18,s*(extent-start),lane*2+.36,"#d2d8d5");
      rect(s*start,-lane,s*(extent-start),lane*2,asphalt);
      const stop = city ? 8.45 : 2.1;
      for (const y of [-.12,.12]) rect(s*stop,y-.049,s*(extent-stop),.098,yellow);
      for (const k of [-1,1]) {
        const edge = city && (vertical || arm(k)) ? lane : 0;
        rect(s*edge,k*(lane-.26)-.055,s*(extent-edge),.11,"#c2cdda");
      }
      if (city) {
        rect(s*8.5-.14,0,.28,s*(lane-.2),paint);
        for (let i=10; i<extent; i+=7.2)
          rect(s*i,s*(lane-.02),s*1.65,s*.22,"#425660");
      }
      for (let i=stop+5; i<extent; i+=22)
        arrow(s*i,s*lane/2,s===1?Math.PI:0);
    }
  }
  function junction() {
    c.save();
    c.translate(offset,0);
    street(across + Math.abs(cx-offset),false);
    if (city) {
      c.save();
      c.rotate(Math.PI/2);
      street(depth,true);
      c.restore();
      for (const s of [-1,1]) {
        zebra(6*s,0,false);
        if (arm(s)) zebra(0,6*s,true);
      }
    } else zebra(0,0,false);
    c.restore();
  }

  const upper = lane * (lanes - 1.5), lower = -1.5 * lane;
  function freeway() {
    const edge = x => merge ? ramp(x)-lane/2 : lower;
    const a = Math.floor(west), b = Math.ceil(east);
    const boundary = dy => Array.from({length:b-a+1},(_,k)=>[a+k,edge(a+k)+dy]);
    function strip(offset,color) {
      poly([[a,upper+offset],...boundary(-offset),[b,upper+offset]],color);
    }
    strip(2.05, "#738076");
    strip(1.52, "#354757");
    strip(0,asphalt);
    rect(a,upper-.06,b-a,.16,yellow);
    stroke(boundary(.07),paint,.16);
    const marker = (start,y,length) => rect(start,y-.078,length,.156,paint);
    for (let i=Math.floor(a/7)*7; i<b; i+=7) {
      for (let j=0; j<lanes-1; j++) marker(i,(j-.5)*lane,3.1);
      if (merge && i<(rampStart+rampEnd)/2) marker(i,lower,2);
    }
    if (merge) {
      if (a<rampStart-11) rect(a,lower-.08,rampStart-11-a,.16,paint);
      arrow(rampStart-7,ramp(rampStart-7),0);
      const enter = rampStart+.23*(rampEnd-rampStart);
      arrow(enter,ramp(enter),.33);
    }
    for (let i=Math.floor(a/5)*5; i<b; i+=5) {
      rect(i,upper+.47,.8,.17,"#9ca7ad70");
      rect(i,edge(i)-.64,.8,.17,"#9ca7ad70");
    }
    for (const s of [-1,1]) {
      const guard = x => s===1 ? upper+1.46 : edge(x)-1.46;
      const line = Array.from({length:b-a+1},(_,i)=>[a+i,guard(a+i)]);
      stroke(line,"#1e3044",.43);
      stroke(line,"#bbc8d2",.21);
      for (let i=Math.floor(a/3)*3; i<b; i+=3)
        rect(i,guard(i)-.19,.19,.38,i%12===0?"#ffd886":"#657789");
    }
  }

  floor();
  rect(west,cy-depth,2*across,2*depth,"#3c6962");
  for (let i=Math.floor(west/7);i<=east/7;i++) {
    const x=i*7;
    rect(x,cy-depth,7,2*depth,i%2?"#ffffff04":"#092a2e0c");
    for (let k=0;k<15;k++)
      rect(x+7*hash(i*40+k), (hash(i*30+k+2)-.5)*2*depth,.33,.13,"#94c09844");
  }
  if (urban) junction();
  else freeway();
  if (goal_x>west && goal_x<east) {
    const start = urban ? -lane+.15 : lower+.1;
    const stop = urban ? -.2 : upper-.1;
    rect(goal_x-.38,start,.76,stop-start,"#56f0c637");
    for(let i=0; i<(stop-start)/.4-1; i++)
      rect(goal_x-.4+(i%2)*.4,start+i*.4,.4,.4,"#78f3d5");
  }
  screen();

  // A small, stable city block layout. Street trees and roof furniture
  // are keyed to map coordinates, never regenerated from the camera clock.
  function tree(x,y,r,key) {
    const [u,v] = project(x,y);
    const [a,b] = project(x,y,1.58*r);
    const size = scale * r;
    disk(u+.42*size,v-.13*size,size*1.05,"#142d3761",pitch);
    if (!flat) {
      disk(u,v,size*.36,"#22313f42",pitch);
      stroke([[u,v],[a,b]],"#544641",size*.22);
    }
    const cool = hash(key)>.5;
    disk(a,b,size,cool?"#17655d":"#26644d",.92);
    disk(a-.23*size,b-.16*size,size*.76,cool?"#269478":"#559263",.91);
    disk(a+.26*size,b-.39*size,size*.52,cool?"#4bae88":"#79ae6e");
    disk(a-.36*size,b-.41*size,size*.41,cool?"#69c59a":"#95c27c",.82);
    disk(a+.37*size,b+.21*size,size*.36,"#084b482b");
  }
  function building(x,y,key,s) {
    const a = 8.9 + hash(key)*1.1, b = 8.2 + hash(key+1)*1.6;
    const z = s<0 ? 2.6+hash(key)*1.5 : 3.8+hash(key+3)*2.7;
    if (!inside(x+a/2,y+b/2,10)) return;
    const warm=hash(key+2)>.6;
    poly(box(x+.9,y-1.3,a+.4,b+.8).map(([u,v])=>project(u,v)), "#10263869");
    slab(x,y,a,b,0,z,warm?"#b1a499":"#95aabd",warm?"#95614e":"#486784",
      warm?"#714c46":"#334964","#bfd1db");
    if (!flat) {
      for (let j=.45; j<z-1; j+=1.65) {
        for (let i=.52;i<a-1.1;i+=1.67) {
          const glass=hash(key+i*4+j)>.65?"#ffe3a6":"#263e58";
          poly([project(x+i,y,j),project(x+i+1.13,y,j),project(x+i+1.13,y,j+1),project(x+i,y,j+1)],glass);
          stroke([project(x+i,y,j),project(x+i+1.13,y,j)],"#e3eff689",1);
        }
        for (let i=.5;i<b-1;i+=1.65)
          poly([project(x,y+i,j),project(x,y+i+1,j),project(x,y+i+1,j+.92),project(x,y+i,j+.92)],"#243e55");
      }
      if (s>0) {
        slab(x+.4,y-.77,a-.8,.93,1.7,2,warm?"#f2b66f":"#70c7ce","#315366","#577692");
        for (let i=.52;i<a-1;i+=1)
          poly(box(x+i,y-.79,.44,.85).map(([u,v])=>project(u,v,2.02)),"#f8edda98");
      }
    }
    const inset = box(x+.34,y+.34,a-.68,b-.68);
    poly(inset.map(([u,v]) => project(u,v,z)),warm?"#958781":"#72899d","#536578",.85);
    slab(x+1.1,y+1.25,2.5,1.75,z,z+.5,"#bfd0d9","#688194","#566f84");
    for (const i of [1.7,2.95]) {
      const [u,v]=project(x+i,y+2.11,z+.52);
      disk(u,v,.49*scale,"#536677",pitch);
      disk(u,v,.21*scale,"#90a5b7",pitch);
    }
    if (hash(key+5)<.55) {
      for(let i=0;i<3;i++) for(let j=0;j<2;j++)
        poly(box(x+4.75+i*1.25,y+3.5+j*1.68,1.2,1.58).map(([u,v])=>project(u,v,z+.08)),
          "#355876","#99abbc",.6);
    } else slab(x+5.8,y+4.6,2,2.1,z,z+.62,"#9aaec1","#526b87","#445770");
  }
  const scenery = [];
  function place(x,y,paint) { scenery.push({depth:x*sin+y*cos,paint}); }
  if (urban) {
    for (let i=Math.floor((west-offset)/11)-1;i<=(east-offset)/11;i++) {
      const x=offset+i*11;
      for(const s of [-1,1]) {
        if (city && arm(s) && (i===-1 || i===0)) continue;
        const k=i*8+s;
        for(let j=0;j<Math.ceil(depth/11);j++) {
          const y = s>0 ? 8.3+j*11 : -19-j*11;
          if (hash(k+37*j)>.17) place(x+5,y+5,()=>building(x+.55,y,k+37*j,s));
          else for (const offset of [2,5,8])
            place(x+offset,y+4,()=>tree(x+offset,y+3+hash(k+offset)*3,1.5,k+offset));
        }
        for (const off of [2.2,8]) {
          const v=6.1*s;
          if (inside(x+off,v,3)) place(x+off,v,()=>tree(x+off,v,1.05,k+off));
        }
      }
    }
    if (city) for (const s of [-1,1]) for (const dx of [-6.2,6.2]) {
      if (!arm(s)) continue;
      const x=offset+dx;
      for(let i=11;i<depth;i+=5.6) place(x,i*s,()=>tree(x,i*s,1.1,x+i));
      place(offset+dx*1.52,s*9.6,()=>tree(offset+dx*1.52,s*9.6,1.28,x+s));
    }
  } else {
    for (let i=Math.floor(west/5); i<=east/5; i++) for(const s of [-1,1]) {
      const side=s===1? upper+4.6 : merge ? ramp(i*5)-6.4 : lower-4.6;
      for (let j=0;j<Math.max(0,(depth-Math.abs(side-cy)+1)/4);j++) {
        const key = i*73+j*2.4+s*11;
        const x=i*5+2.7*hash(key), y=side+s*(j*4+2.1*hash(key+1));
        if (!inside(x,y,5) || hash(key+2)<.25) continue;
        place(x,y,()=>tree(x,y,1.05+hash(key+3)*1.03,key));
      }
    }
  }
  scenery.sort((a,b)=>b.depth-a.depth);
  for(const item of scenery) item.paint();

  // Draw forecasts underneath the current footprints. Estimate frames supply
  // the actual 0.5, 1 and 2 s predictions. Only legacy / oracle use dead reckoning.
  if (layers.forecasts) {
    c.setLineDash([Math.max(2,scale*.23),Math.max(3,scale*.39)]);
    for (const a of actors) {
      if (sensor) {
        const points = a.future.map(([x,y])=>project(x,y));
        const focus = focused(a);
        stroke([project(a.x,a.y),...points],focus?"#fff":"#edb8ff",focus?3:compact?1.4:2);
        points.forEach((p,i) => {
          disk(...p,(focus?3:2)+i*.55,"#64327a");
          disk(...p,(focus?2:1.3)+i*.55,focus?"#fff":"#f4c7ff");
        });
        continue;
      }
      if (a.speed < .05) continue;
      const d = a.speed*1.5;
      const end = project(a.x+d*Math.cos(a.yaw),a.y+d*Math.sin(a.yaw));
      stroke([project(a.x,a.y),end],"#efb9ffcb",compact?1.25:1.65);
      disk(...end,compact?1.6:2.2,"#ecadff");
    }
    c.setLineDash([]);
  }
  if (layers.path && path.length) {
    const pts = [project(ego.x,ego.y),...path.map(([x,y])=>project(x,y))];
    const size = Math.max(1.9, scale*.18);
    stroke(pts,"#0b324693",size+3);
    stroke(pts,"#6cf9cb",size);
    disk(...pts.at(-1),size*1.45,"#b2ffe6");
    disk(...pts.at(-1),size*.78,"#18867b");
  }

  const blocked = [];
  function signalHead(x,y) {
    if (signal==="none") return;
    const [u,v]=project(x,y);
    const r=Math.max(2.7,Math.min(5.7,.36*scale)), top=v-(flat?0:1.65*scale);
    const bulb = {red:"#ff5552",amber:"#ffd243",green:"#5cffa3"};
    if (!flat) {
      stroke([[u,v],[u,top]],"#223346",r*.83);
      disk(u,v,r*.86,"#314254",pitch);
    }
    c.beginPath();
    c.roundRect(u-1.65*r, top-8.95*r,r*3.3,9*r,r*.9);
    c.fillStyle="#101d31";
    c.fill();
    c.strokeStyle="#d7e5ed";
    c.lineWidth=1;
    c.stroke();
    for (const [i,key] of ["red","amber","green"].entries()) {
      const yy = top-r*(7.3-i*2.85);
      const active=key===signal;
      disk(u,yy,r,active?bulb[key]:"#3e5161");
      if (active) {
        disk(u,yy,r*1.65,bulb[key]+"47");
        disk(u-r*.23,yy-r*.24,r*.42,"#ffffff6d");
      }
    }
    blocked.push([u-2*r,top-9*r,u+2*r,v+r]);
  }
  if (city) {
    signalHead(offset-8.7,4.8);
    signalHead(offset+8.7,4.8);
  }

  const palette = [
    ["#ff936a","#d76042","#974035"],
    ["#e9f0fa","#a5b6cf","#6d829a"],
    ["#ad9cff","#8373ce","#5e4c93"],
    ["#f7c267","#cb8f37","#906333"],
    ["#e27590","#c04c6d","#863752"],
    ["#92cfc6","#509b98","#37716e"],
  ];
  const visible = [ego,...(sensor && !layers.tracks ? [] : actors)]
    .filter(a=>inside(a.x,a.y,Math.max(3,a.length)));
  function footprint(a, margin) {
    const dx=Math.cos(a.yaw), dy=Math.sin(a.yaw);
    const l=a.length*.5+margin, b=a.width*.5+margin;
    const result = box(-l,-b,2*l,2*b).map(([x,y])=>project(a.x+x*dx-y*dy,a.y+x*dy+y*dx));
    return [...result,result[0]];
  }
  if (sensor) for (const a of visible) {
    const stale=a.age>0;
    const pts=footprint(a,a.sigma);
    if (stale) c.setLineDash([3,3]);
    poly(pts,stale?"#e9c9ff24":"#8efffa26",stale?"#e3bcf9":"#89f9ff",compact?1.05:1.5);
    if (stale) c.setLineDash([]);
  }
  const people = [];
  function car(a) {
    const selected = a===ego, truck = a.kind==="truck";
    const [roof,body,shade] = selected ? ["#6ecaff","#237fff","#104ba5"] : palette[colorIndex(a.id)%palette.length];
    const dx=Math.cos(a.yaw), dy=Math.sin(a.yaw);
    const L=a.length, W=a.width;
    // x and y below are local fractions of vehicle length and width.
    const at=(x,y,z=0)=>project(a.x+x*L*dx-y*W*dy,a.y+x*L*dy+y*W*dx,z);
    const face=(pts,color,edge)=>poly(pts.map(p=>at(...p)),color,edge,.65);
    const deck=(x1,x2,y1,y2,z,color)=>face([[x1,y1,z],[x2,y1,z],[x2,y2,z],[x1,y2,z]],color);
    function hull(x1,x2,b,z,k=.05) {
      return [[x1+k,-b],[x2-k,-b],[x2,-b+.11],[x2,b-.11],
        [x2-k,b],[x1+k,b],[x1,b-.11],[x1,-b+.11]].map(([x,y])=>at(x,y,z));
    }
    const shadow=hull(-.5,.5,.54,.01).map(([u,v])=>[u+.15*scale,v+.16*scale]);
    poly(shadow,"#102031aa","#101e324d",Math.max(1.5,.22*scale));
    if (selected) {
      const ring=hull(-.57,.57,.68,0);
      poly(ring,"#238aff30","#75d4ff",Math.max(1.2,.09*scale));
    }
    const wheelX = truck ? [-.36,-.25,.34] : [-.31,.31];
    function wheels(side) {
      for (const x of wheelX) {
        if (flat) {deck(x-.34/L,x+.34/L,side*.44,side*.54,.25,"#101a29");continue;}
        const ring = r=>Array.from({length:12},(_,k)=>{
          const t=k*Math.PI/6;
          return at(x+r*Math.cos(t)/L,side*.505,.34+r*Math.sin(t));
        });
        poly(ring(.345),"#101b2a","#253447",.55);
        poly(ring(.185),"#9caeba","#18243c",.5);
        poly(ring(.073),"#384e64");
      }
    }
    const near = Math.cos(a.yaw+angle)>0 ? -1 : 1;
    wheels(-near);
    prism(hull(-.49,.49,.48,.17),hull(-.50,.50,.50,.75),body,shade,shade,"#182d46");
    if (truck) {
      const cargo = (x1,x2,b,z) => [[x1,-b],[x2,-b],[x2,b],[x1,b]].map(([x,y])=>at(x,y,z));
      prism(cargo(-.5,.178,.48,.63),cargo(-.5,.178,.48,2.42),"#b2c8d8","#71899f","#647b90","#e7eff9");
      for(let j=0;j<8;j++) deck(-.46+j*.08,-.446+j*.08,-.43,.43,2.43,"#dfe9f1a0");
      face([[-.48,near*.485,1],[.16,near*.485,1],[.16,near*.485,1.32],[-.48,near*.485,1.32]],body);
      prism(cargo(.20,.475,.46,.77),cargo(.21,.434,.44,1.95),roof,body,shade);
      face([[.44,-.4,1.78],[.48,-.4,1.15],[.48,.4,1.15],[.44,.4,1.78]],"#163348");
      face([[.25,near*.463,.94],[.45,near*.463,.94],[.42,near*.452,1.71],[.25,near*.452,1.71]],"#233e55");
    } else {
      // Tapered greenhouse, two windows on each side and sloped glass.
      prism(hull(-.34,.30,.45,.77),hull(-.217,.129,.378,1.39),"#193954","#18334c","#2b4a65");
      for (const s of [-1,1]) {
        const strip=[[-.33,.44,.8],[-.21,.38,1.39],[.13,.38,1.39],[.30,.44,.8]];
        stroke(strip.map(([x,y,z])=>at(x,y*s,z)),roof,Math.max(.75,.07*scale));
        stroke([at(-.04,.38*s,1.38),at(-.04,.45*s,.77)],body,Math.max(.85,.09*scale));
        deck(.1,.15,s*.455,s*.565,.83,roof);
        deck(.382,.45,s*.32,s*.35,.78,roof+"99");
      }
      face([[.132,-.35,1.38],[.30,-.405,.83],[.30,.405,.83],[.132,.35,1.38]],"#173353");
      face([[.138,-.338,1.37],[.276,-.4,.89],[.276,-.19,.89],[.138,.06,1.37]],"#4d7b93");
      face([[-.217,-.34,1.38],[-.346,-.4,.82],[-.346,.4,.82],[-.217,.34,1.38]],"#23415d");
      poly(hull(-.221,.133,.375,1.413,.035),roof,"#d3ecfa9f",.7);
      deck(-.173,.083,-.288,.288,1.42,selected?"#166dfa":body);
      if(selected) {
        const arrow = [[-.094,-.175],[.028,0],[-.094,.175]];
        stroke(arrow.map(([x,y])=>at(x,y,1.44)),"#ffffff",Math.max(1.2,.12*scale));
      }
    }
    wheels(near);
    for (const side of [-1,1]) {
      const light=(x,z,color)=>stroke([at(x,side*.23,z),at(x,side*.394,z)],color,Math.max(1,.14*scale));
      light(.478,.793,"#fff7c4");
      light(-.49,truck?1.42:.73,selected && frame.road.accel<-.5?"#ff2346":"#fb6c61");
    }
    const footprint = [...hull(-.51,.51,.55,.0),...hull(-.4,.36,.5,truck?2.48:1.45)];
    return [Math.min(...footprint.map(p=>p[0])),Math.min(...footprint.map(p=>p[1])),
      Math.max(...footprint.map(p=>p[0])),Math.max(...footprint.map(p=>p[1]))];
  }
  function person(a) {
    const key=colorIndex(a.id), size=Math.max(1,8/scale);
    const dx=Math.cos(a.yaw),dy=Math.sin(a.yaw);
    const at=(x,y,z)=> project(a.x+size*(x*dx-y*dy),a.y+size*(x*dy+y*dx),z*size);
    const q=scale*size;
    const swing=a.speed>.02 ? Math.sin(frame.t*Math.PI*2*a.speed/.9+key%11) : 0;
    const rise=.05*Math.abs(swing);
    const shirt=key%2 ? "#ffad42" : "#ffcf6e";
    const [u,v]=at(0,0,0);
    disk(u+.17*q,v+.06*q,q*.43,"#1222319c",pitch);
    for(const side of [-1,1]) {
      const phase = swing*side;
      const foot=at(phase*.34,.14*side,.085+.06*Math.max(0,phase));
      stroke([at(0,.13*side,.86+rise),at(.10+phase*.15,.14*side,.45),foot],"#132b48",q*.18);
      stroke([foot,at(phase*.34+.12,.14*side,.05)],"#e6edf7",q*.14);
    }
    stroke([at(0,0,.82+rise),at(.04,0,1.28+rise)],"#663e37",.57*q);
    stroke([at(0,0,.82+rise),at(.04,0,1.28+rise)],shirt,.49*q);
    for(const side of [-1,1]) {
      const phase = -swing*side;
      const hand=at(.10+phase*.30,.32*side,.90+rise);
      stroke([at(.04,.18*side,1.28+rise),at(phase*.12,.30*side,1.05+rise),hand],shirt,.17*q);
      disk(...hand,.086*q,"#ffe1b7");
    }
    const [aX,aY]=at(.08,0,1.57+rise);
    disk(aX,aY,.205*q,"#2b2331");
    disk(...at(.16,0,1.56+rise),.152*q,"#edb585");
    disk(...at(.045,0,1.64+rise),.17*q,"#453044");
    return [u-q*.55,Math.min(v-.48*q,aY-.24*q),u+.55*q,v+.42*q];
  }
  const subjects=[];
  visible.sort((a,b)=>Y(a.x,a.y)-Y(b.x,b.y));
  for (const actor of visible) {
    if (actor.kind==="person") {people.push(actor);continue;}
    const bounds=car(actor);
    blocked.push(bounds);
    subjects.push({actor,bounds});
  }
  for (const actor of people) {
    const bounds=person(actor);
    blocked.push(bounds);
    subjects.push({actor,bounds});
  }
  if (sensor && layers.reference) {
    c.setLineDash([5,3]);
    for (const a of [road.ego,...road.actors]) {
      if (!inside(a.x,a.y,a.length)) continue;
      const outline=footprint(a,0);
      stroke(outline,"#573108d9",3);
      stroke(outline,"#ffbd66",1.75);
      blocked.push([Math.min(...outline.map(p=>p[0])),Math.min(...outline.map(p=>p[1])),
        Math.max(...outline.map(p=>p[0])),Math.max(...outline.map(p=>p[1]))]);
    }
    c.setLineDash([]);
  }
  if (sensor && layers.scan) {
    const dx=Math.cos(ego.yaw), dy=Math.sin(ego.yaw);
    const radius=compact?1.25:1.7;
    for (const [x,y] of sensor.scan) {
      const point=project(ego.x+dx*x-dy*y,ego.y+dy*x+dx*y);
      disk(...point,radius+.7,"#005367");
      disk(...point,radius,"#5deaff");
    }
  }
  if (sensor && layers.focus && layers.tracks) {
    const track = visible.find(focused);
    if (track) {
      const outline = footprint(track,track.sigma+.2);
      stroke(outline,"#141941",4);
      stroke(outline,"#fff",2);
    }
  }

  // Reserved top and bottom margins sit behind Studio's status and legend.
  const veil=c.createLinearGradient(0,0,0,h);
  veil.addColorStop(0,"#07192fde");
  veil.addColorStop(.2,"#0a1b3014");
  veil.addColorStop(.5,"#0a1b3000");
  veil.addColorStop(.77,"#0a1b3010");
  veil.addColorStop(1,"#081931df");
  rect(0,0,w,h,veil);

  if (layers.labels) {
    const font = compact ? 10 : 11;
    c.font = "600 "+font+"px system-ui, sans-serif";
    c.textBaseline="middle";
    c.textAlign="center";
    const score = a=>focused(a) ? -200 : a===ego ? -100 : Math.hypot(a.x-ego.x,a.y-ego.y);
    subjects.sort((a,b)=>score(a.actor)-score(b.actor));
    let remaining = compact ? 2 : 4;
    for(const {actor:a,bounds:[x1,y1,x2,y2]} of subjects) {
      if (!remaining) break;
      const x=(x1+x2)/2;
      if (x<0 || x>w || y2<48 || y1>h-48) continue;
      const name = a===ego ? "EGO" : (sensor ? "#" : "")+a.id.slice(0,12);
      const label = name+"  "+a.speed.toFixed(1)+" m/s";
      const bw=Math.ceil(c.measureText(label).width)+14, bh=font+9;
      const left=Math.min(w-bw-5,Math.max(5,x-bw/2));
      const accent=a===ego?"#90d3ff":a.kind==="person"?"#ffcf80":"#edf4ff";
      for(const above of [true,false]) {
        const y=above?y1-bh-7:y2+7;
        if (y<51 || y+bh>h-46) continue;
        if (blocked.some(([l,t,r,b])=>left<r+3&&left+bw>l-3&&y<b+3&&y+bh>t-3)) continue;
        stroke([[x,above?y1:y2],[x,above?y+bh:y]],accent,1);
        c.beginPath();
        c.roundRect(left,y,bw,bh,5);
        c.fillStyle=a===ego?"#0b377be8":"#12243be0";
        c.fill();
        c.strokeStyle=a===ego?"#8ed2ff":"#f7faff4d";
        c.lineWidth=1;
        c.stroke();
        c.fillStyle=accent;
        c.fillText(label,left+bw/2,y+bh/2);
        blocked.push([left,y,left+bw,y+bh]);
        --remaining;
        break;
      }
    }
  }
  c.restore();
}
