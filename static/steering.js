/* Local charts, no external scripts or data transmission. Links below charts provide keyboard access. */
(() => {
  const charts = Array.from(document.querySelectorAll('.steering-chart'));
  if (!charts.length) return;
  const money = n => new Intl.NumberFormat('de-CH', {maximumFractionDigits:0}).format(n/100);
  const colors = () => {const s=getComputedStyle(document.documentElement); return Object.fromEntries(['muted','line','green','orange','accent','text','bg'].map(k=>[k,s.getPropertyValue('--'+k).trim()]));};
  function draw(canvas) {
    const pts=JSON.parse(canvas.dataset.points), kind=canvas.dataset.kind, c=colors();
    const w=canvas.clientWidth,h=canvas.clientHeight;if(!w||!h||!pts.length)return;
    const dpr=window.devicePixelRatio||1;canvas.width=w*dpr;canvas.height=h*dpr;
    const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);ctx.font='11px system-ui';
    const vals=pts.flatMap(p=>kind==='line'?[p.value]:[p.income,p.expense,p.net]).filter(Number.isFinite);
    const lo=vals.length?Math.min(0,...vals):0,hi=vals.length?Math.max(0,...vals):0;
    const min=kind==='line'&&lo===0&&vals.length?Math.min(...vals)*.98:lo;
    const max=hi===min?min+100:hi+(hi-min)*.08;
    const left=72,right=9,top=12,bottom=h-25,step=(w-left-right)/pts.length;
    const x=i=>left+(i+.5)*step,y=v=>bottom-(v-min)/(max-min)*(bottom-top);
    ctx.textAlign='right';ctx.textBaseline='middle';
    for(let i=0;i<=4;i++){const v=min+(max-min)*i/4,yy=y(v);ctx.strokeStyle=c.line;ctx.beginPath();ctx.moveTo(left,yy);ctx.lineTo(w-right,yy);ctx.stroke();ctx.fillStyle=c.muted;ctx.fillText(money(v),left-7,yy);}
    const labelStep=Math.max(1,Math.ceil(pts.length*42/(w-left-right)));
    pts.forEach((p,i)=>{
      if(p.month===canvas.dataset.selected){ctx.fillStyle=c.line;ctx.fillRect(x(i)-step/2,top,step,bottom-top);}
      if(i%labelStep===0||i===pts.length-1){ctx.fillStyle=c.muted;ctx.textAlign='center';ctx.fillText(p.month.slice(5)+'/'+p.month.slice(2,4),x(i),h-9);}
      if(kind==='cashflow'&&Number.isFinite(p.net)){
        const bw=Math.max(2,Math.min(11,step/3.5));
        for(const [v,offset,color] of [[p.income,-bw*.65,c.green],[p.expense,bw*.65,c.orange]]){
          const yy=y(v),zz=y(0);ctx.fillStyle=color;ctx.strokeStyle=color;ctx.globalAlpha=p.phase==='forecast'?.55:.9;
          if(p.phase==='forecast'){ctx.setLineDash([3,2]);ctx.strokeRect(x(i)+offset-bw/2,Math.min(yy,zz),bw,Math.max(1,Math.abs(zz-yy)));ctx.setLineDash([]);}
          else ctx.fillRect(x(i)+offset-bw/2,Math.min(yy,zz),bw,Math.max(1,Math.abs(zz-yy)));
        }
        ctx.globalAlpha=1;
      }
    });
    const field=kind==='line'?'value':'net';
    ctx.lineWidth=2;ctx.strokeStyle=c.accent;ctx.fillStyle=c.accent;
    pts.forEach((p,i)=>{
      if(!Number.isFinite(p[field]))return;
      const prev=pts[i-1];if(prev&&Number.isFinite(prev[field])){ctx.setLineDash(p.phase==='forecast'?[5,4]:[]);ctx.beginPath();ctx.moveTo(x(i-1),y(prev[field]));ctx.lineTo(x(i),y(p[field]));ctx.stroke();}
      ctx.setLineDash([]);ctx.beginPath();ctx.arc(x(i),y(p[field]),2.5,0,Math.PI*2);ctx.fill();
    });
    if(!vals.length){ctx.fillStyle=c.muted;ctx.textAlign='center';ctx.fillText('Noch keine Daten',w/2,h/2);}
    canvas.onmousemove=e=>{const i=Math.floor((e.offsetX-left)/step),p=pts[i];canvas.style.cursor=p?'pointer':'default';canvas.title=p?(p.month+' · '+(p.phase==='forecast'?'Forecast':'Actual')+' · '+(kind==='line'?(Number.isFinite(p.value)?'CHF '+money(p.value):'keine Daten'):(Number.isFinite(p.net)?'Einnahmen CHF '+money(p.income)+' · Ausgaben CHF '+money(p.expense)+' · Netto CHF '+money(p.net):'keine Daten'))):'';};
    canvas.onclick=e=>{const p=pts[Math.floor((e.offsetX-left)/step)];if(p)location.href='/'+canvas.dataset.area+'?month='+encodeURIComponent(p.month)+(canvas.dataset.area==='forecast'?'&months='+canvas.dataset.horizon:'')+'#month-detail';};
  }
  const redraw=()=>charts.forEach(draw);new ResizeObserver(redraw).observe(document.querySelector('main'));new MutationObserver(redraw).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});redraw();
})();
