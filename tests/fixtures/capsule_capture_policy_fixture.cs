using System;
using OpenComputerUseDesktop;
class CapturePolicyFixture {
 static int checks;
 static void Check(bool ok, string label) { if(!ok) throw new Exception(label); checks++; }
 static int Main() {
  uint? actual=0; int writes=0;
  Func<uint?> get=()=>actual;
  Func<uint,bool> put=v=>{ writes++; actual=v; return true; };
  var p=new CapsuleCapturePolicy();
  Check(!p.Validate(get),"not initialized");
  Check(p.Apply(false,get,put)&&actual==0&&writes==1,"initial ordinary visible");
  Check(p.Validate(get),"ordinary validate");
  Check(p.Apply(false,get,put)&&writes==1,"no redundant native write");
  Check(p.Apply(true,get,put)&&actual==0x11,"protect before observe");
  Check(p.Validate(get),"protected validation");
  Check(p.Apply(false,get,put)&&actual==0,"restore ordinary after retirement");
  actual=0x11;
  Check(!p.Apply(false,get,put)&&actual==0x11,"transition cannot launder mismatch");
  actual=0;
  Check(!p.Validate(get)&&!p.Apply(false,get,put),"mismatch latches");
  p=new CapsuleCapturePolicy();
  Check(p.Apply(false,get,put),"fresh");
  Check(!p.Apply(true,get,v=>false),"write failure blocks");
  Check(!p.Validate(get),"write failure remains latched");
  p=new CapsuleCapturePolicy();
  Check(p.Apply(false,get,put),"fresh 2");
  Check(!p.Apply(true,get,v=>true),"lying setter fails readback");
  p=new CapsuleCapturePolicy();
  Check(!p.Apply(false,()=>null,put),"unreadable fails closed");
  Check(!p.Apply(false,get,put),"unreadable cannot recover automatically");
  p=new CapsuleCapturePolicy(); actual=0;
  Check(p.Apply(false,get,put)&&p.Apply(true,get,put),"active protected setup");
  actual=0;
  Check(!p.Validate(get)&&!p.Apply(false,get,put),"unexpected active change stops capture/work");
  p=new CapsuleCapturePolicy(); actual=0;
  Check(p.Apply(false,get,put)&&p.Apply(true,get,put),"retry protected setup");
  Check(!p.Apply(false,get,v=>false)&&actual==0x11,"failed restore stays fail-closed");
  Console.WriteLine("PASS "+checks); return 0;
 }
}
