const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const html=fs.readFileSync(__dirname+'/Install.html','utf8');
for(const [id,os] of [['mac','macOS'],['win','Windows']]){
 assert.ok(html.includes('id="'+id+'" href="https://github.com/dandanlee/BREMEN/releases/latest/download/BREMEN-'+os+'-Setup.zip"'));
}
const script=html.split('<script>')[1].split('</script>')[0];
for(const [platform,ua,touch,expected] of [['MacIntel','Safari',0,'mac'],['macOS','Chrome',0,'mac'],['Win32','Edge',10,'win'],['Windows','Chrome',0,'win'],['MacIntel','Safari',5,''],['Linux','Firefox',0,''],['iPhone','iPhone',1,'']]){
 const els={mac:{href:'mac'},win:{href:'win'},title:{},intro:{},get:{hidden:true},steps:{},run:{},limit:{}};
 vm.runInNewContext(script,{navigator:{platform,userAgent:ua,maxTouchPoints:touch},document:{getElementById:id=>els[id]}});
 assert.equal(els.get.hidden? '':els.get.href,expected);
}
console.log('PASS seven installer platform cases');
