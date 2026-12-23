"""Run the studio's JS against a deterministic recorder and clock, without a device."""
import shutil
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(shutil.which("node"), "JavaScript runtime required")
class StudioTests(unittest.TestCase):
    def run_js(self, script):
        folder = Path(__file__).resolve().parents[1] / "miniapp" / "assets" / "studio"
        result = subprocess.run(
            ["node", "-"], cwd=folder, input="""
const assert = require('node:assert/strict');
const read = file => require('node:fs').readFileSync(file, 'utf8');
""" + script, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_label_pdf_always_has_only_four_registration_marks(self):
        self.run_js(r"""
eval(read("print.js")+";globalThis.printTest=printEngine");
(async()=>{
  const marked=await (await printTest.makePDF(1,[],0)).text();
  assert.match(marked,/MediaBox \[0 0 595.276 841.89\]/);
  assert.ok(marked.includes('2.835 w'));
  assert.equal((marked.match(/^S$/gm)||[]).length,4);
  assert.ok(marked.includes('139.7818'));
  assert.ok(!read("bridge.js").includes('registration.checked'));
})().catch(e=>{console.error(e);process.exitCode=1});
""")

    def test_sleeve_guides_survive_cross_cuts_and_keep_creaser_axes(self):
        self.run_js(r"""
eval(read("print.js").replace("return {bounds,makePDF,size}", "return {jacketMarks,jacketArt}")+";globalThis.geometry=printEngine");
const marks=geometry.jacketMarks();
// Read the same point sets which are sent to the PDF plotter.
const paths=Array.from(marks.matchAll(/0 g ((?:[-.\d]+ [-.\d]+ [ml] )+)h f/g),
  m=>Array.from(m[1].matchAll(/([-.\d]+) ([-.\d]+) [ml]/g),p=>[+p[1],+p[2]]));
const triangles=paths.filter(p=>p.length===3),folds=paths.filter(p=>p.length===4);
assert.equal(triangles.length,14);
for(const [axis,edge,lo,hi,count] of [
  [0,141.4758,323.3235,637.4199,3],[0,452.5242,323.3235,637.4199,3],
  [1,12.1481,140.0978,453.9022,4],[1,637.4199,141.4758,452.5242,4]]){
  const keep=triangles.filter(t=>t[0][axis]===edge);
  assert.equal(keep.length,count);
  for(const t of keep){
    assert.ok(t.every(p=>p[1-axis]>lo&&p[1-axis]<hi));
    assert.ok(t.slice(1).every(p=>(p[axis]-edge)*(edge<297?-1:1)>3.9));
  }
}
assert.deepEqual(folds.map(t=>t[0][0]),[140.1041,140.1041,453.8959,453.8959]);
assert.ok(marks.includes("121 314.8949 m 129 314.8949 l"));
assert.ok(marks.includes("473 314.8949 m 465 314.8949 l"));
assert.ok(marks.includes("118 324.8949 m"));
assert.ok(marks.includes("476 324.8949 m"));
for(const flip of [0,1]){
 const front=geometry.jacketArt(flip,flip,false);
 const back=geometry.jacketArt(1-flip,flip,false);
 assert.ok(front.startsWith('135.4758 324.8949 323.0484 318.525 re W n'));
 assert.ok(back.startsWith('134.1041 6.1481 325.7918 318.7468 re W n'));
 for(const txt of [front,back]){
   assert.equal((txt.match(/ Do Q/g)||[]).length,5);
   assert.ok(txt.includes(flip?'0 -320.1417 -320.1417 0':'0 320.1417 320.1417 0'));
 }
}
""")

    def test_spillover_and_undo_respect_gaps_and_side_limits(self):
        self.run_js(r"""
const src=read('studio.js'),queues=[[{duration:658}],[{duration:654}]];
const settings=[{gap:2},{gap:2}],positions=[0,0],rpm=45;
const noop=()=>{},draw=noop,message=noop,markSuccess=noop,saveSoon=noop,cue=noop,stopPlayback=noop;
const selected=()=>queues[0][positions[0]];
function element(){return {
 children:[],append(...items){this.children.push(...items)},setAttribute:noop,
 replaceChildren(){this.children=[]},scrollIntoView:noop
}}
const document={createElement:element},panel=element(),undo=element();
const $=s=>s==='#trackIssues'?panel:undo;
let side=0,reading=false,askLink=false;
eval(src.slice(src.indexOf('function dismissUndo'),src.indexOf('const speeds='))+
 src.slice(src.indexOf('function clock('),src.indexOf('function selected('))+
 src.slice(src.indexOf('const faceName='),src.indexOf('function timeLeft('))+
 src.slice(src.indexOf('function trackButton('),src.indexOf('function moveTrack('))+
 src.slice(src.indexOf('const trackIssues='),src.indexOf('function showMusic('))+
 `function showMusic(){showIssues()}
 const track={duration:5,file:{name:"test.wav"}};
 trackIssues[0].push({name:track.file.name,track});
 showIssues();
 const buttons=()=>panel.children[0].children.slice(1).map(n=>n.textContent);
 assert.deepEqual(buttons(),['×']); // Only fits B without its mandatory gap.
 queues[1][0].duration=653;
 showIssues();
 assert.deepEqual(buttons(),['Добавить на B','×']);
 const add=panel.children[0].children[1];
 add.onclick();add.onclick();
 assert.equal(queues[1].length,2);
 assert.equal(sideSeconds(1),660);
 assert.equal(trackIssues[0].length,0);
 side=1;
 removeTrack(1,track);
 assert.equal(queues[1].length,1);
 queues[1][0].duration=654;
 undo.children[1].onclick();
 assert.equal(queues[1].length,1);
 queues[1][0].duration=653;
 undo.children[1].onclick();
 assert.deepEqual(queues[1].at(-1),track);
 assert.ok(undo.hidden);
 queues[0]=Array.from({length:30},()=>({duration:1}));
 assert.match(trackProblem(0,track),/30/);
 clearEditingState();`);
""")

    def test_side_buttons_target_the_named_queue(self):
        self.run_js(r"""
const src=read('studio.js'),queues=[[],[]],buttons=[0,1].map(k=>({dataset:{musicSide:String(k)}}));
const trackIssues=[[],[]];
let side=0,targetYaw=120,reading=false,opened=[],picked=[],value='';
const tunes={showModal(){opened.push(side)}},stopTurn=()=>{},stopPlayback=()=>{};
const rotate=yaw=>{side=yaw/180},showMusic=()=>{},message=()=>{},all=()=>buttons;
const $=s=>s==='#tracks'?{click(){picked.push(side)}}:{value};
eval(src.slice(src.indexOf('function openMusic('),src.indexOf('function requestLink(')));
buttons[1].onclick();
assert.equal(targetYaw,180);
queues[1].push({duration:12});
buttons[1].onclick();
buttons[0].onclick();
value='https://example.org/music';
buttons[0].onclick();
assert.deepEqual(opened,[1,1,0,0]);
assert.deepEqual(picked,[1,0]);
""")

    def test_artwork_faces_are_independent_of_disc_angle(self):
        self.run_js(r"""
const src=read('preview.js'),art=[[null,null],[null,null]];
let side=0,kit=0,targetYaw=0,editing=0;
const noop=()=>{},saveSoon=noop,ui=noop,showArtwork=noop,resetZoom=noop,stopTurn=noop,stopPlayback=noop;
const rotate=angle=>{side=angle/180},copy={},$=()=>copy;
const section=(a,b)=>src.slice(src.indexOf(a),src.indexOf(b,src.indexOf(a)));
eval(section('function artworkSummary(', 'function updateArtButtons(')+
     section('function setArtwork(', "all('.sw')")+ "globalThis.applyFace=setArtwork;globalThis.summary=artworkSummary;");
const label={src:'b'},cover={src:'back'};
applyFace(1,label);
assert.equal(side,1);
assert.deepEqual(art[0],[null,label]);
assert.equal(summary(0,art[0]),'Только B');
copy.onclick();
assert.deepEqual(art[0],[label,label]);
applyFace(0,null);
assert.deepEqual(art[0],[null,label]);
editing=1;
applyFace(1,cover);
rotate(0);
assert.equal(summary(1,art[1]),'Только оборот');
assert.deepEqual(art[1],[null,cover]);
copy.onclick();
assert.deepEqual(art[1],[cover,cover]);
applyFace(1,null);applyFace(0,null);
assert.equal(kit,2);
assert.deepEqual(art[0],[null,label]);
""")

    def test_track_moves_keep_selected_track(self):
        self.run_js(r"""
const src=read('studio.js');
eval(src.slice(src.indexOf('function moveTrack('),src.indexOf('function dragHandle('))+
     'globalThis.move=moveTrack;');
const q=['a','b','c','d'];
assert.equal(move(q,0,3,'b'),0);
assert.deepEqual(q,['b','c','d','a']);
assert.equal(move(q,3,1,'a'),1);
assert.deepEqual(q,['b','a','c','d']);
assert.equal(move(q,2,2,'a'),1);
""")

    def test_preview_geometry(self):
        self.run_js("""
const src = read('preview.js');
const section = (a,b) => src.slice(src.indexOf(a),src.indexOf(b,src.indexOf(a)));
const layoutFor = new Function(section('const cutStart','let rpm=') + 'let rpm=100/3;' +
    section('function layout(k)','function material') +
    'return {layout,settings,queues,speed:value=>rpm=value}');
const {layout,settings,queues,speed} = layoutFor();
assert.equal(layout(0).bands[0][1]*150,146.5);
queues[0]=[{duration:180},{duration:140}];
assert(layout(1).blank);
assert.equal(layout(0).bands.length,2);
assert.equal(layout(0).bands[0][1]*150,146.5);
assert.equal(settings[0].pitch,8.5);
const used=layout(0).used;
settings[0].pitch=7;
assert(layout(0).used>used);
settings[0].pitch=8.5;
speed(45);
assert(layout(0).used>used);
queues[0]=[{duration:3000}];
assert.equal(layout(0).end,.4);
""")

    def test_remaining_time_and_format_checks(self):
        self.run_js(r"""
const src=read('studio.js');
const helpers=new Function("const queues=[[],[]],settings=[{gap:2},{gap:2}];let rpm=100/3;"+
    src.slice(src.indexOf('const faceName='),src.indexOf('let askLink='))+
    src.slice(src.indexOf('const audioTypes='),src.indexOf('// Read AIFF'))+
    'return {sideLimit,sideSeconds,queues,musicFormat}');
const {sideLimit,sideSeconds,queues,musicFormat}=helpers();
assert.equal(sideLimit(),960);assert.equal(sideLimit(45),660);
queues[0].push({duration:300});
assert.equal(sideSeconds(0,658),960);
assert(sideSeconds(0,658.1)>sideLimit());
assert.equal(sideSeconds(0),300);assert.equal(sideSeconds(1),0);
queues[0].push({duration:358});assert.equal(sideSeconds(0),660);
queues[0].shift();assert.equal(sideSeconds(0),358);
async function check(name,header,expected,type=''){
 const f=Object.assign(new Blob([header],{type}),{name});
 assert.equal(await musicFormat(f),expected,name);
}
(async()=>{
 await check('a.MP3','ID3',true);
 await check('b.flac','fLaC',true);
 await check('c.aif','FORM....AIFF',true);
 await check('d.wav','RIFF....WAVE',true);
 await check('e.ogg','OggS'+'\0'.repeat(22)+'\x01\x10OpusHead',true);
 await check('video.ogg','OggS'+'\0'.repeat(22)+'\x01\x10theora',false);
 await check('renamed.wav','....ftypisom',false);
 await check('clip.mp4','....ftypisom',false);
 await check('sound.m4a','....ftypM4A ',false);
 await check('clip.wav','RIFF....WAVE',false,'video/mp4');
})().catch(err=>{console.error(err);process.exitCode=1});
""")

    def test_movie_deadlines_and_retry(self):
        self.run_js("""
const src=read('export.js');
const elements={}, $=id=>elements[id]??={};
let timeout,recorder,active=false,taskId=0,cancelMovie,saved=0,failed=0;
const document={addEventListener(){},removeEventListener(){}};
const deliver={open:true},meter={},audio={},angle=0,rpm=45,side=0,kit=0,idx=31,textured=new Set();
const begin=()=>++taskId, selected=()=>({file:{}}), stopPlayback=()=>{};
const URL={createObjectURL(){return 'blob:test'},revokeObjectURL(){}};
const setTimeout=(fn,ms)=>timeout={fn,ms},clearTimeout=()=>timeout=null;
const setInterval=()=>active=true,clearInterval=()=>active=false;
const stream={getTracks:()=>[],getAudioTracks:()=>[{}],addTrack(){}};
class HTMLCanvasElement {captureStream(){return stream}}
const renderProduct=(size,face,mode,opts)=>{
 assert.equal(opts.transparent,false);
 return {paint(){},work:new HTMLCanvasElement()}
};
class MediaRecorder {
 static isTypeSupported(){return true}
 constructor(){recorder=this;this.mimeType='video/mp4'}
 start(){this.state='recording'}
 stop(){this.state='inactive'}
}
const window={MediaRecorder};
class Audio {play(){return Promise.resolve()} pause(){} removeAttribute(){} load(){}}
class AudioContext {
 createMediaStreamDestination(){return {stream}}
 createMediaElementSource(){return {connect(){}}}
 resume(){return new Promise(()=>{})}
 async close(){}
}
function fail(){failed++}
function finish(key,blob,name){assert.equal(name,'KROOG_A.mp4');assert(blob.size);saved++}
eval(src.slice(src.indexOf('const movieDuration=')));
const ready=()=>new Promise(resolve=>setImmediate(resolve));
(async()=>{
 $('#sound').checked=true;
 $('#movie').onclick();
 assert.equal(timeout.ms,5000);
 timeout.fn();
 assert.equal(failed,1);
 assert.equal($('#silentMovie').hidden,false);
 $('#silentMovie').onclick();await ready();
 assert.equal(timeout.ms,9000);assert(active);
 timeout.fn();assert(!active);assert.equal(timeout.ms,5000);
 const delayed=recorder.onstop;
 timeout.fn();assert.equal(failed,2);
 $('#silentMovie').onclick();await ready();
 delayed();assert(active);assert.equal(saved,0);
 cancelMovie();assert(!active);assert.equal(timeout,null);
 $('#sound').checked=false;
 $('#movie').onclick();await ready();
 timeout.fn();recorder.ondataavailable({data:new Blob(['clip'])});recorder.onstop();
 assert.equal(saved,1);assert.equal(timeout,null);assert.equal(failed,2);
})().catch(err=>{console.error(err);process.exitCode=1});
""")
