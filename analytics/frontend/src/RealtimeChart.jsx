import React,{useEffect,useRef} from 'react';
import {Chart,LineController,LineElement,PointElement,LinearScale,Tooltip,Filler} from 'chart.js';
Chart.register(LineController,LineElement,PointElement,LinearScale,Tooltip,Filler);
const animationSubscribers=new Set();
let animationFrame=0;
function runAnimationFrame(timestamp){
 animationFrame=0;
 if(document.hidden)return;
 for(const draw of animationSubscribers)draw(timestamp);
 if(animationSubscribers.size&&!document.hidden)animationFrame=requestAnimationFrame(runAnimationFrame);
}
function scheduleAnimationFrame(){
 if(document.hidden||animationFrame||!animationSubscribers.size)return;
 animationFrame=requestAnimationFrame(runAnimationFrame);
}
function handleVisibilityChange(){
 if(document.hidden){if(animationFrame)cancelAnimationFrame(animationFrame);animationFrame=0;}
 else scheduleAnimationFrame();
}
document.addEventListener('visibilitychange',handleVisibilityChange);
function subscribeAnimationFrame(draw){
 animationSubscribers.add(draw);scheduleAnimationFrame();
 return ()=>{
  animationSubscribers.delete(draw);
  if(!animationSubscribers.size&&animationFrame){cancelAnimationFrame(animationFrame);animationFrame=0;}
 };
}
const css=(name,fallback='')=>getComputedStyle(document.documentElement).getPropertyValue(name).trim()||fallback;
function alpha(color,opacity){
 const hex=color.match(/^#([\da-f]{3}|[\da-f]{6})$/i);
 if(hex){let value=hex[1];if(value.length===3)value=value.split('').map(x=>x+x).join('');const n=parseInt(value,16);return `rgba(${(n>>16)&255}, ${(n>>8)&255}, ${n&255}, ${opacity})`;}
 const rgb=color.match(/rgba?\(([^)]+)\)/i);
 if(rgb){const values=rgb[1].split(',').slice(0,3).map(x=>Number.parseFloat(x.trim()));if(values.length===3&&values.every(Number.isFinite))return `rgba(${values.join(', ')}, ${opacity})`;}
 return color;
}
const timeLabel=value=>new Date(value).toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit',second:'2-digit'});
function rightBufferFor(points){
 if(points.length<4)return 1000;const gaps=[];
 for(let i=Math.max(1,points.length-20);i<points.length;i++){const gap=points[i].x-points[i-1].x;if(gap>0)gaps.push(gap);}
 if(gaps.length<3)return 1000;gaps.sort((a,b)=>a-b);
 return Math.max(1000,Math.min(2500,gaps[Math.min(gaps.length-1,Math.floor(gaps.length*.9))]||1000));
}
const staticTicks={id:'xcacheStaticTicks',afterDraw(chart){
 const scale=chart.options.scales.x,area=chart.chartArea;if(!scale||scale.min==null||scale.max==null||!area)return;
 const ctx=chart.ctx,width=area.right-area.left;ctx.save();ctx.font='10px JetBrains Mono, monospace';ctx.textBaseline='top';
 const labelWidth=ctx.measureText(timeLabel(scale.min)).width,count=Math.min(7,Math.max(1,Math.floor(width/(labelWidth+20))));
 if(count===1){ctx.fillStyle=alpha(css('--text-muted','#64748b'),.7);ctx.textAlign='right';ctx.fillText(timeLabel(scale.max),area.right,area.bottom+6);}
 else for(let i=0;i<count;i++){const f=i/(count-1),x=Math.round(area.left+f*width);ctx.beginPath();ctx.strokeStyle=alpha(css('--border','#94a3b8'),.18);ctx.lineWidth=1;ctx.moveTo(x+.5,area.top);ctx.lineTo(x+.5,area.bottom);ctx.stroke();ctx.fillStyle=alpha(css('--text-muted','#64748b'),.7);ctx.textAlign=i===0?'left':i===count-1?'right':'center';ctx.fillText(timeLabel(scale.min+f*(scale.max-scale.min)),x,area.bottom+6);}
 ctx.restore();
}};
function paint(chart,series,format){
 chart.data.datasets.forEach((dataset,i)=>{const spec=series[i],color=css(spec.color,'#38bdf8');dataset.borderColor=color;dataset.backgroundColor=alpha(color,spec.fillOpacity??.09);});
 chart.options.scales.y.grid.color=alpha(css('--border','#94a3b8'),.2);chart.options.scales.y.ticks.color=css('--text-muted','#64748b');
 chart.options.plugins.tooltip.backgroundColor=alpha(css('--bg-deep','#0b1220'),.96);chart.options.plugins.tooltip.borderColor=alpha(css('--border','#94a3b8'),.55);
 chart.options.plugins.tooltip.titleColor=css('--text-main','#e2e8f0');chart.options.plugins.tooltip.bodyColor=css('--text-main','#e2e8f0');chart.options.scales.y.ticks.callback=format;
}
export function RealtimeChart({points=[],series,format,windowSeconds=60,ariaLabel,active=true,className=''}){
 const canvasRef=useRef(null),chartRef=useRef(null),clockRef=useRef({serverOffset:0,lastSampleTs:0,yMax:1,targetYMax:1,rightBuffer:1000,targetRightBuffer:1000,points:[]});
 useEffect(()=>{
  if(!canvasRef.current)return;const now=Date.now();
  const chart=new Chart(canvasRef.current,{type:'line',plugins:[staticTicks],data:{datasets:series.map(spec=>({label:spec.label,data:[],borderWidth:1.5,tension:.3,pointRadius:0,pointHoverRadius:3,fill:true,spanGaps:false}))},
   options:{responsive:true,maintainAspectRatio:false,devicePixelRatio:Math.min(window.devicePixelRatio||1,1.5),animation:false,interaction:{mode:'index',intersect:false},
    plugins:{legend:{display:false},tooltip:{borderWidth:1,titleFont:{family:'JetBrains Mono, monospace',size:10},bodyFont:{family:'JetBrains Mono, monospace',size:10},callbacks:{title:items=>items.length?timeLabel(items[0].parsed.x):'',label:item=>' '+item.dataset.label+': '+format(item.parsed.y)}}},
    scales:{x:{type:'linear',display:true,min:now-windowSeconds*1000-1000,max:now-1000,grid:{display:false},border:{display:false},ticks:{display:false},afterFit:s=>{s.height=26}},
     y:{beginAtZero:true,max:1,grid:{},ticks:{font:{family:'JetBrains Mono, monospace',size:10},callback:format}}}}});
  chartRef.current=chart;paint(chart,series,format);
  const observer=new MutationObserver(()=>{paint(chart,series,format);chart.update('none')});observer.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
  return ()=>{observer.disconnect();chart.destroy();chartRef.current=null};
 },[series,format,windowSeconds]);
 useEffect(()=>{
  const chart=chartRef.current;if(!chart)return;
  const normalized=(Array.isArray(points)?points:[]).map(point=>{const x=Date.parse(point.ts??point.timestamp);if(!Number.isFinite(x))return null;const item={x};for(const spec of series){const value=point[spec.key],v=value==null?null:Number(value);item[spec.key]=v!=null&&Number.isFinite(v)?v:null;}return item;}).filter(Boolean);
  const clock=clockRef.current,hadPreviousSample=clock.lastSampleTs>0;clock.points=normalized;const last=normalized[normalized.length-1];
  if(last){
   const raw=last.x-Date.now();clock.serverOffset=clock.serverOffset?clock.serverOffset+(raw-clock.serverOffset)*.1:raw;clock.lastSampleTs=last.x;
   clock.targetRightBuffer=rightBufferFor(normalized);
   let max=0;for(const point of normalized)for(const spec of series){const value=point[spec.key];if(typeof value==='number'&&value>max)max=value;}
   clock.targetYMax=max||1;
   if(!hadPreviousSample){clock.yMax=clock.targetYMax;clock.rightBuffer=clock.targetRightBuffer;}
  }else{
   clock.serverOffset=0;clock.lastSampleTs=0;clock.rightBuffer=1000;clock.targetRightBuffer=1000;clock.yMax=1;clock.targetYMax=1;
  }
  chart.data.datasets.forEach((ds,i)=>{const key=series[i].key;ds.data=normalized.map(p=>({x:p.x,y:p[key]}));});
  const anchor=Date.now()+clock.serverOffset;
  chart.options.scales.x.min=anchor-windowSeconds*1000-clock.rightBuffer;chart.options.scales.x.max=anchor-clock.rightBuffer;chart.options.scales.y.max=clock.yMax;chart.update('none');
 },[points,series,format,windowSeconds]);
 const hasSamples=Array.isArray(points)&&points.length>=2;
 useEffect(()=>{
  let lastTick=0,visible=true,unsubscribe=null,observer=null;
  const draw=timestamp=>{
   const chart=chartRef.current,clock=clockRef.current;
   if(!chart||!clock.lastSampleTs||timestamp-lastTick<33)return;
   const elapsed=lastTick?Math.min(timestamp-lastTick,1000):33;lastTick=timestamp;
   const now=Date.now(),anchor=now+clock.serverOffset,target=clock.targetRightBuffer,budget=elapsed*.25,delta=target-clock.rightBuffer;
   clock.rightBuffer+=Math.abs(delta)<=budget?delta:Math.sign(delta)*budget;
   const left=anchor-windowSeconds*1000-clock.rightBuffer;
   let removed=false;for(const ds of chart.data.datasets)while(ds.data.length&&ds.data[0].x<left-3000){ds.data.shift();removed=true;}
   if(removed){let max=0;for(const ds of chart.data.datasets)for(const p of ds.data)if(typeof p.y==='number'&&p.y>max)max=p;clock.targetYMax=max||1;}
   clock.yMax+=(clock.targetYMax-clock.yMax)*.08;
   chart.options.scales.x.min=left;chart.options.scales.x.max=anchor-clock.rightBuffer;chart.options.scales.y.max=clock.yMax;
   chart.update('none');
  };
  const sync=()=>{
   if(active&&hasSamples&&visible&&!document.hidden){if(!unsubscribe)unsubscribe=subscribeAnimationFrame(draw);}
   else{unsubscribe?.();unsubscribe=null;lastTick=0;}
  };
  const target=canvasRef.current?.parentElement||canvasRef.current;
  if(typeof IntersectionObserver!=='undefined'&&target){
   visible=false;
   observer=new IntersectionObserver(entries=>{visible=entries.some(entry=>entry.isIntersecting);sync();},{rootMargin:'160px'});
   observer.observe(target);
  }
  sync();
  return ()=>{observer?.disconnect();unsubscribe?.()};
 },[active,hasSamples,windowSeconds]);
 return <div className={'dash-chart realtime-chart '+className}><canvas ref={canvasRef} role="img" aria-label={ariaLabel}/></div>;
}
