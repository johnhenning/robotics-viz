"use strict";

// Draw a single recorded MuJoCo snapshot. World coordinates are metres, with
// upward Z. The presentation camera is independent of the overhead RGB sensor.
function drawGrasp(canvas, g, flat) {
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h || !g) return;
  const dpr = Math.min(3, window.devicePixelRatio || 1);
  if (canvas.width !== Math.round(w * dpr)) canvas.width = Math.round(w * dpr);
  if (canvas.height !== Math.round(h * dpr)) canvas.height = Math.round(h * dpr);
  const c = canvas.getContext("2d");
  c.save();
  c.setTransform(dpr, 0, 0, dpr, 0, 0);
  c.lineJoin = c.lineCap = "round";
  c.setLineDash([]);

  const [base, shoulder, elbow, wrist, palm] = g.joints;
  const [width, depth] = g.table;
  const a = flat ? 0 : .28, ca = Math.cos(a), sa = Math.sin(a);
  const pitch = flat ? 1 : .56, lift = Math.sqrt(1 - pitch * pitch);
  const up = (x, y, z = 0) => pitch * (x * sa + y * ca) + lift * z;
  // Reserve headroom as the elbow swings behind the back edge of the table.
  const back = Math.max(flat ? .37 : .435, up(...elbow) + .066);
  const front = up(width / 2, depth / 2, .05);
  const top = Math.min(48, .135 * h), bottom = Math.min(21, .06 * h);
  const scale = Math.min((w - 18) / (width * ca + depth * sa + .03),
    (h - top - bottom) / (front + back));
  const cy = (h + top - bottom + (back - front) * scale) / 2;
  const project = (x, y, z) => [w / 2 + scale * (x * ca - y * sa), cy - scale * up(x, y, z)];
  const tau = Math.PI * 2;
  const led = g.error ? "#ff705e" : g.holding ? "#76ffd3" : g.status === "running" ? "#ffc666" : "#57cfff";

  function gradient(p, q, colors) {
    const paint = c.createLinearGradient(...p, ...q);
    colors.forEach((color, i) => paint.addColorStop(i / (colors.length - 1), color));
    return paint;
  }
  function path(points, fill, line, weight = 1) {
    c.beginPath();
    for (const [x, y] of points) c.lineTo(x, y);
    if (fill) {
      c.closePath();
      c.fillStyle = fill;
      c.fill();
    }
    if (line) {
      c.strokeStyle = line;
      c.lineWidth = weight;
      c.stroke();
    }
  }
  function disc([x, y], radius, fill, edge) {
    c.beginPath();
    c.ellipse(x, y, radius, radius * pitch, 0, 0, tau);
    c.fillStyle = fill;
    c.fill();
    if (edge) {
      c.lineWidth = .8;
      c.strokeStyle = edge;
      c.stroke();
    }
  }
  function rect(x, y, dx, dy, yaw = 0, cut = 0) {
    const u = dx / 2, v = dy / 2;
    const pts = cut ? [[-u+cut,-v],[u-cut,-v],[u,-v+cut],[u,v-cut],
      [u-cut,v],[-u+cut,v],[-u,v-cut],[-u,-v+cut]] : [[-u,-v],[u,-v],[u,v],[-u,v]];
    return pts.map(([i, j]) => [x + i * Math.cos(yaw) - j * Math.sin(yaw),
      y + i * Math.sin(yaw) + j * Math.cos(yaw)]);
  }
  const plane = (points, z = 0) => points.map(([x,y]) => project(x,y,z));
  function solid(points, z, height, colors, edge = "#ecfdff60") {
    const roof = plane(points, z + height);
    if (!flat) {
      const floor = plane(points, z);
      for (let i = 0; i < points.length; ++i) {
        const j = (i+1) % points.length;
        if (roof[j][0] <= roof[i][0]) continue;
        const paint = roof[j][1] < roof[i][1] ? colors[1] : colors[2];
        path([floor[i], floor[j], roof[j], roof[i]], paint, "#06132455", .7);
      }
    }
    path(roof, colors[0], edge, .9);
  }
  // Axially shaded bearing housings, with pitched circular caps.
  function bearing([x, y], z, height, radius, dark = false, cap = null) {
    const [u, v] = project(x, y, z + height);
    const low = project(x, y, z)[1], r = radius * scale;
    const steel = dark ? ["#172638","#40536c","#1e3043","#0a1522","#223853"]
      : ["#49617a","#d3dfed","#90a9bf","#50647a","#869eb4"];
    if (!flat) {
      const paint = gradient([u-r,v],[u+r,v],steel);
      disc([u,low],r,paint,"#05132588");
      c.fillStyle = paint;
      c.fillRect(u-r,v,2*r,low-v);
    }
    disc([u,v], r, cap || (dark ? "#394c63" : "#e1ebf4"), dark ? "#122132" : "#f4fcff");
  }
  function bolt(x,y,z,r) {
    const [u,v] = project(x,y,z);
    disc([u,v],scale*r,"#142239","#c7deee99");
    path([[u-r*scale*.5,v],[u+r*scale*.5,v]],null,"#8195ad",.7);
  }

  const sky = c.createRadialGradient(w*.48,h*.44,0,w*.48,h*.44,Math.max(w,h)*.68);
  sky.addColorStop(0,"#203854");
  sky.addColorStop(1,"#091426");
  c.fillStyle = sky;
  c.fillRect(0,0,w,h);
  const span = (w+h) / (scale * pitch);
  for (let i = -Math.ceil(span*5); i <= span*5; ++i) {
    const t = i*.1;
    path([project(t,-span,-.07),project(t,span,-.07)],null,"#83aac014",.7);
    path([project(-span,t,-.07),project(span,t,-.07)],null,"#83aac014",.7);
  }
  const slab = rect(0,0,width,depth,0,.022);
  c.save();
  c.shadowColor = "#000b";
  c.shadowBlur = scale * dpr * .045;
  c.shadowOffsetY = scale * dpr * .022;
  path(plane(slab,-.036),"#05131f");
  c.restore();
  solid(slab,-.044,.032,["#647e94","#263a51","#12233b"]);
  solid(slab,-.012,.012,["#869cb0","#496179","#364962"]);
  const surface = rect(0,0,width-.026,depth-.026,0,.014);
  path(plane(surface),gradient(project(-.4,.34),project(.2,-.35),["#3a5068","#293f56","#24354d"]),"#17283c");
  for (let i=-9; i<=9; i++) {
    for (let j=-5; j<=5; j++)
      disc(project(.05*i,.05*j),Math.max(.8, .0022*scale),"#a5c2d549");
    const t = i*.05, size = i%2 ? .008 : .014;
    path([project(t,-.296),project(t,-.296+size)],null,"#adcad985",1);
  }
  for (const x of [-1,1]) for (const y of [-1,1]) bolt(.45*x,.28*y,0,.007);

  for (const zone of g.zones) {
    const {x,y,w:dx,h:dy,name} = zone;
    const dest = g.destination === name && g.status === "running";
    const color = dest ? "#62ffd1" : "#a2cbe6";
    c.setLineDash([5,4]);
    path(plane(rect(x,y,dx,dy,0,.012)),dest ? "#34e1bd2a" : "#90cbed15",color,1.1);
    c.setLineDash([]);
    for (const sx of [-1,1]) for (const sy of [-1,1]) {
      const u = x+sx*dx/2, v = y+sy*dy/2;
      path(plane([[u-.027*sx,v],[u,v],[u,v-.027*sy]]),null,color,1.9);
    }
    c.fillStyle = color;
    c.font = "bold "+Math.min(14,Math.max(9,.026*scale))+"px ui-monospace,monospace";
    c.textAlign = "center";
    c.textBaseline = "middle";
    c.fillText(name.toUpperCase(),...project(x,y-dy/2-.048));
  }

  // Joint shadows are projected onto the table with a small height-dependent offset.
  function linkShape(p, q, breadth) {
    const dx=q[0]-p[0], dy=q[1]-p[1];
    return rect((p[0]+q[0])/2,(p[1]+q[1])/2,Math.hypot(dx,dy),breadth,Math.atan2(dy,dx),.007);
  }
  if (!flat) {
    c.save();
    path(plane(surface),"#00000001");
    c.clip();
    c.shadowColor="#06132088";
    c.shadowBlur=.024*scale*dpr;
    for (const [p,q] of [[shoulder,elbow],[elbow,wrist]]) {
      const shade = linkShape(p,q,.057).map(([x,y]) => [x+.028,y-.048]);
      path(plane(shade),"#09182953");
    }
    disc(project(palm[0],palm[1]),.055*scale,"#06162742");
    c.restore();
  }

  const cubes = {
    red: ["#ff7378","#ed404d","#a62039"],
    green: ["#62efab","#2cbe79","#108454"],
    blue: ["#75b5ff","#3576f0","#2144ae"],
  };
  function block(b) {
    const {x,y,z,yaw,color} = b;
    const footprint = rect(x,y,.05,.05,yaw);
    c.save();
    c.shadowColor = "#020c1dcc";
    c.shadowBlur = scale*dpr*(.005+.08*z);
    path(plane(rect(x+.05*z,y-.12*z,.051,.051,yaw)),"#020d1f88");
    c.restore();
    if (g.color === color && g.status === "running")
      path(plane(rect(x,y,.075,.075,yaw,.008)),null,"#fff1ad",1.3);
    solid(footprint,z-.025,.05,cubes[color],"#ffffff99");
    path(plane(rect(x,y,.044,.044,yaw),z+.025),"#ffffff12","#ffffff42",.7);
  }
  const blocks = [...g.blocks].sort((p,q) => up(q.x,q.y)-up(p.x,p.y));
  if (!flat) blocks.forEach(block);

  const dark = ["#445b75","#192b40","#0e1e32"];
  const steel = ["#dae5eb","#97adc2","#647f98"];
  const [bx,by] = base;
  bearing(base,0,.018,.058,true);
  bearing(base,.018,.014,.05);
  bearing(base,.032,shoulder[2]-.077,.039);
  bearing(base,shoulder[2]-.052,.01,.041,true,led);
  bearing(base,shoulder[2]-.042,.018,.044,true);
  function link(p,q,breadth,thickness) {
    const pts = linkShape(p,q,breadth);
    const face = gradient(project(...p),project(...q),["#b0c4d7","#f9fcff","#c3d4e3"]);
    solid(pts,p[2]-thickness/2,thickness,[face,"#8ba1b6","#536e89"]);
    const inset = linkShape(p,q,.017);
    path(plane(inset,p[2]+thickness/2),"#7393ae","#fcffffaa",.8);
    path(plane([p,q],p[2]+thickness/2),null,"#c1e6f6",Math.max(1,scale*.003));
  }
  function joint(p,r) {
    bearing(p,p[2]-.027,.048,r);
    bearing(p,p[2]+.021,.009,r*.91,true);
    bearing(p,p[2]+.030,.007,r*.68,false);
    disc(project(p[0],p[1],p[2]+.037),r*.34*scale,"#546980");
    for (let i=0;i<4;i++)
      bolt(p[0]+r*.51*Math.cos(i*tau/4),p[1]+r*.51*Math.sin(i*tau/4),p[2]+.037,.003);
  }
  link(shoulder,elbow,.052,.038);
  joint(shoulder,.048);
  // A status lamp above the fixed pedestal.
  const lamp = project(bx,by,shoulder[2]+.038);
  c.save();
  c.shadowColor = led;
  c.shadowBlur = 9*dpr;
  disc(lamp,Math.max(3,scale*.011),led);
  c.restore();

  const [x,y,z] = palm;
  if (!flat) {
    bearing(wrist,z,wrist[2]-z,.015);
    bearing(wrist,z,.012,.023,true);
    solid(rect(x,y,.132,.05,0,.005),z-.015,.03,steel);
    solid(rect(x,y-.025,.116,.004),z-.01,.012,dark);
  }
  link(elbow,wrist,.046,.032);
  joint(elbow,.041);
  bearing(wrist,wrist[2]-.024,.05,.034,true);
  bearing(wrist,wrist[2]+.026,.012,.024);
  // The sliding shaft protrudes above the wrist as the palm rises.
  if (!flat) {
    bearing(wrist,wrist[2]+.038,Math.max(.002,z-.09),.011);
    bearing(wrist,wrist[2]+.038+Math.max(.002,z-.09),.007,.014,true);
  } else {
    // X-ray the central carriage in plan view so finger separation and the
    // cube under the wrist stay visible during a two-sided grasp.
    path(plane(rect(x,y,.132,.05,0,.006)),"#cadaeb70","#e8f6ff",1);
    blocks.forEach(block);
  }
  g.fingers.forEach(([fx,fy,fz],i) => {
    if (!flat) solid(rect(fx,fy,.012,.023),fz+.025,.028,steel);
    solid(rect(fx,fy,.014,.056),fz-.025,.05,dark,"#abc4df");
    const tip = fx + (i ? -.006 : .006);
    path([project(tip,fy-.026,fz+.025),project(tip,fy+.026,fz+.025)],null,
      g.contacts[i] ? "#69ffcc" : "#f0b560",Math.max(1,scale*.004));
  });
  c.restore();
}
