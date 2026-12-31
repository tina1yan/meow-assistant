// All timestamps, positions and actor names are generated in memory. No file inputs.
using System;
using System.Linq;
using Row = System.Collections.Generic.Dictionary<string, object>;

namespace ZhaoyingHud {
    internal static class MirrorExamples {
        const long Start = 1600000000000L;
        static void Require(bool value, string why) {
            if (!value) throw new InvalidOperationException(why);
        }
        static Row Point(string id, double x, double z) {
            return new Row {{"actor", id}, {"pos", new double[] {x, z}}, {"createdAt", Start+310}};
        }
        static Row Goal(string id, int i) {
            return Point(id, i%2 == 0 ? -5.5 : 5.5, i<2 ? -5.5 : 5.5);
        }
        static Row Board(int first, int second, int code) {
            var m = new[] {Point("nw",-11,-11),Point("ne",11,-11),Point("hub",0,0),
                           Point("sw",-11,11),Point("se",11,11)};
            for (int i=0; i<5; ++i) m[i]["k"] = (code>>(2*i)) & 3;
            var green = Point("green",19,19);
            var gold = Point("gold",-19,-19);
            green["goal"]="a";
            gold["goal"]="b";
            return new Row {
                {"updatedAt", Start+1100}, {"mirrors",m},
                {"shops", new[] {green,gold,Point("blue",19,-19),Point("red",-19,19)}},
                {"targets",new[] {Goal("a",first),Goal("b",second)}},
                {"portals",new[] {Point("e",22,0),Point("w",-22,0),Point("n",0,-22),Point("s",0,22)}}
            };
        }
        static void Notify(MirrorRound round,int ms,string id,string code,int level=0,string kind="update") {
            round.Eat(new Row {{"observedAt", Start+ms}, {"kind",kind}, {"targetActorHash",id},
                               {"buffNo",code}, {"charge_level",level}});
        }
        static MirrorRound NewRound(bool reverse=false) {
            var round = new MirrorRound();
            Notify(round,0,"arena","2050068");
            if (reverse) {
                Notify(round,100,"gold","2050126");
                Notify(round,200,"green","2050122");
            } else {
                Notify(round,100,"green","2050122");
                Notify(round,200,"gold","2050126");
            }
            return round;
        }
        static void Color() {
            Require(MirrorRound.ShopColor("金箱子","右上")=="蓝","Blue is named for the shop");
            Require(MirrorRound.ShopColor("铃铛香炉","左上")=="金","Gold corner");
            Require(MirrorRound.ShopColor("金丝绣球","左下")=="红","Red corner");
            Require(MirrorRound.ShopColor("元宝龟","右下")=="绿","Green corner");
            Require(MirrorRound.ShopColor("金箱子","左上")=="","Conflicting evidence");
        }
        static void Alignment() {
            var c = new AlignmentCheck();
            var m = new MapData();
            var order = new Frame("转镜",true){Slots=new[]{0},Counts=new[]{1,0,0,0,0}};
            var done = new Frame("已通",true){Done=true,Required=new[]{1,-1,-1,-1,-1}};
            c.Observe(order,m,"x",Start);
            m.Turning[0]=true;
            Frame v = c.Observe(done,m,"x",Start+20);
            Require(!v.Done && v.Pending && v.Orders, "Keep the last instruction during rotation");
            Require(!c.Observe(done,m,"x",Start+180).Done,"Never finish on an animation alone");
            m.Turning[0]=false;
            Require(c.Observe(done,m,"x",Start+181).Done,"Settled route");
            Require(!c.Observe(done,m,"y",Start+182).Done,"A new goal resets confirmation");
            Require(!c.Observe(done,m,"y",Start+331).Done,"149 ms is too early");
            Require(c.Observe(done,m,"y",Start+332).Done,"150 ms stable");
        }
        static void Priority(Row b, bool reverse) {
            string top=reverse?"金猫":"绿猫",bottom=reverse?"绿猫":"金猫";
            string later=reverse?"green":"gold",earlier=reverse?"gold":"green";
            var r=NewRound(reverse);
            r.Describe(b,Start+1100,Start);
            for (int level=0;level<=16;level++) {
                Notify(r,1350+level,"blue","2050084",16);
                Notify(r,1350+level,later,"2050084",level);
                Frame f=r.Describe(b,Start+1350+level,Start).Race();
                Require(f.Next!=null && f.Top.CatLabel==top && f.Bottom.CatLabel==bottom,"Row drift");
                Require(f.CatLabel==(level<16?top:bottom),"Priority for charge "+level);
                Require(f.Next.Sound=="","Secondary audio");
            }
            Notify(r,1400,earlier,"2050084",16);
            Require(r.Describe(b,Start+1400,Start).CatLabel==bottom,"First fully committed wins");
            Notify(r,1500,earlier,"2050047",0,"remove");
            Require(r.Describe(b,Start+1500,Start).CatLabel==top,"In-flight first");
            Notify(r,1600,"arena","2050068",0,"remove");
            Require(r.Describe(b,Start+1600,Start).Race().Quiet,"Round closed");
        }
        static void Retry(Row board) {
            var r = new MirrorRound();
            Notify(r,0,"arena","2050068");
            Notify(r,100,"green","2050122");
            Notify(r,120,"green","2050070");
            Notify(r,200,"gold","2050084",16);
            Notify(r,210,"green","2050084",16);
            Notify(r,230,"green","2050047");
            Notify(r,300,"green","2050047",0,"remove");
            Notify(r,305,"courier","2050070");
            Notify(r,308,"courier","2050048");
            board["cats"]=new[] {Point("courier",15,15)};
            var onRoad=r.Describe(board,Start+1100,Start);
            Require(onRoad.Map.Moving && onRoad.Next==null && onRoad.CatLabel=="绿猫","Single order");
            Notify(r,1200,"courier","2050048",0,"remove");
            board["cats"]=new Row[0];
            board["updatedAt"]=Start+1200;
            var again=r.Describe(board,Start+1200,Start).Race();
            Require(!again.Map.Moving && again.Orders && again.CatLabel=="绿猫","Retry without second payment");
            Notify(r,1300,"arena","2050094");
            Require(r.Describe(board,Start+1300,Start).Race().Quiet,"End single after confirmed delivery");
        }
        static void GoldRed() {
            Row b=Board(0,1,0);
            var shops=J.Rows(b,"shops").ToArray();
            shops[0].Remove("goal");
            shops[3]["goal"]="a";
            var r=new MirrorRound();
            Notify(r,0,"arena","2050068");
            Notify(r,100,"gold","2050126");
            Notify(r,200,"red","2050123");
            Notify(r,310,"red","2050084",1);
            r.Describe(b,Start+1100,Start);
            Frame a=r.Describe(b,Start+1300,Start).Race();
            Require(a.Top==a && a.CatLabel=="金猫" && a.Bottom.CatLabel=="红猫","A stray red coin");
            Notify(r,1350,"red","2050084",16);
            Frame v=r.Describe(b,Start+1350,Start).Race();
            Require(v.Bottom==v && v.CatLabel=="红猫" && v.Top.CatLabel=="金猫","Star moves, rows stay");
        }
        static void Main() {
            Color();
            Alignment();
            int count=0,complete=0,shared=0;
            Row example=null;
            for(int a=0;a<4;a++) for(int b=0;b<4;b++) {
                if (a==b) continue;
                for (int code=0;code<1024;code++) {
                    var board=Board(a,b,code);
                    var round=NewRound();
                    round.Describe(board,Start+1100,Start);
                    Frame f=round.Describe(board,Start+1300,Start).Race();
                    ++count;
                    if (f.Next==null) continue;
                    ++complete;
                    if (example==null && f.Orders && f.Next.Orders) example=board;
                    Require(f.Top==f && f.Top.CatLabel=="绿猫" && f.Bottom.CatLabel=="金猫","Wrong rows");
                    Require(f.Next.Sound=="","Non-priority voice");
                    foreach(int i in f.Next.Slots) {
                        Require(Theme.Soft(f,f.Next,i)==f.Map.Locked[i],"Shared mirror did not dim");
                        if (f.Map.Locked[i]) ++shared;
                    }
                }
            }
            Console.WriteLine("Synthetic boards={0}, dual={1}, dimmed slots={2}",count,complete,shared);
            Require(example!=null && count==12288 && complete==count && shared==2128,"Example coverage");
            Priority(example,false);
            Priority(example,true);
            Retry(example);
            GoldRed();
            Console.WriteLine("PASS colors, timing, priorities, audio, stable rows, shared mirrors, retry, gold/red, end");
        }
    }
}
