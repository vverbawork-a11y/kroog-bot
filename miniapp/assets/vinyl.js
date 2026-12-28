"use strict";
// One crop for the gallery, order preview and exports. The JPGs stay intact.
const vinylPhotos=(()=>{
  function zoom(i){
    if([10,15,24].includes(i))return 2.36; // ruler
    if([5,7,12,23,30].includes(i))return 1.74; // shelf
    if([3,6,13,14,16,17,18,21,22,26,27,28,29].includes(i))return 1.54; // stand
    return 1.30;
  }
  // Specular hairlines around the label recess are visible even on the
  // supplier JPGs. Sample across the two narrow bands, never along them:
  // the radial streaks in marble stock should continue through the bands.
  function soften(g,i,original){
    const n=g.canvas.width,half=n/2,scale=960*0.975/zoom(i)/n;
    const clear=i===26;
    const extent=Math.min(half,Math.ceil((clear?260:164)/scale));
    const data=g.getImageData(half-extent,half-extent,extent*2,extent*2);
    const pixels=data.data,src=pixels.slice(),stride=data.width;
    // Radii in the 960px reference frame. The raw fallback has wider margins.
    const sample=original?124:131;
    const spindleGlare=[15,21,24,30,31].includes(i);
    for(let y=0;y<stride;y++){
      const dy=y+.5-extent;
      for(let x=0;x<stride;x++){
        const dx=x+.5-extent,d=Math.sqrt(dx*dx+dy*dy),r=d*scale;
        if(clear ? r<108||r>237 : Math.abs(r-sample)>18&&Math.abs(r-sample*.64)>16&&
           !(spindleGlare&&r>=17&&r<=34))continue;
        const step=(clear?9:4)/(d*scale);
        const a=4*(Math.round(dx*step)+stride*Math.round(dy*step));
        const b=4*(Math.round(dx*step*2)+stride*Math.round(dy*step*2));
        for(let p=4*(x+y*stride),end=p+3;p<end;p++){
          // Median of five, with neither per-pixel allocations nor a full-image blur.
          const lo=Math.max(Math.min(src[p-a],src[p+a]),Math.min(src[p-b],src[p+b]));
          const hi=Math.min(Math.max(src[p-a],src[p+a]),Math.max(src[p-b],src[p+b]));
          pixels[p]=Math.max(Math.min(lo,hi),Math.min(Math.max(lo,hi),src[p]));
        }
      }
    }
    g.putImageData(data,half-extent,half-extent);
  }
  function render(img,i){
    const canvas=document.createElement('canvas');
    const fraction=.975/zoom(i),size=img.naturalWidth*fraction;
    const n=canvas.width=canvas.height=Math.round(480*fraction)*2;
    const g=canvas.getContext('2d',{willReadFrequently:true});
    if(!g)return null;
    g.drawImage(img,(img.naturalWidth-size)/2,(img.naturalHeight-size)/2,size,size,0,0,n,n);
    // Restrictive WebViews can block pixel reads. Keep the unfiltered photograph.
    try{soften(g,i,!!img.dataset.fallback)}catch(error){if(error.name!=="SecurityError")throw error}
    return canvas;
  }
  return {render,zoom};
})();
