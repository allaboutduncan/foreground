"""Stand-ins for a Yamaha receiver: a MusicCast unit (JSON) and an older RX-V (YNC XML).

Written from Yamaha's YXC API specification and from what YNC clients send and read (the rxv library,
yamaha-remote). Neither has been checked against a real receiver.
"""
import io
import json
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET


def _not_found(request):
    return urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, io.BytesIO(b""))


class MusicCast:
    def __init__(self, tone=True, names=True):
        self.requests = []
        self.down = False
        self.names = names
        self.status = {
            "response_code": 0, "power": "on", "input": "hdmi1", "volume": 60, "max_volume": 161, "mute": False,
            "sound_program": "straight", "tone_control": {"mode": "manual", "bass": 0, "treble": 2},
            "actual_volume": {"mode": "db", "value": -50.5, "unit": "dB"},
        }
        functions = ["power", "volume", "mute", "sound_program"] + (["tone_control"] if tone else [])
        ranges = [{"id": "volume", "min": 0, "max": 161, "step": 1}]
        if tone:
            ranges.append({"id": "tone_control", "min": -12, "max": 12, "step": 1})
        self.features = {
            "response_code": 0,
            "zone": [{"id": "main", "func_list": functions, "input_list": ["hdmi1", "hdmi2", "net_radio", "bluetooth"],
                      "sound_program_list": ["munich", "straight", "7ch_stereo"], "range_step": ranges}],
        }

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        if self.down:
            raise urllib.error.URLError("timed out")
        parts = urllib.parse.urlsplit(request.full_url)
        if not parts.path.startswith("/YamahaExtendedControl/v1/"):
            raise _not_found(request)
        path = parts.path[len("/YamahaExtendedControl/v1"):]
        query = dict(urllib.parse.parse_qsl(parts.query))
        answer = self.answer(path, query)
        if answer is None:
            raise _not_found(request)
        return io.BytesIO(json.dumps(answer).encode())

    def answer(self, path, query):
        s = self.status
        if path == "/system/getDeviceInfo":
            return {"response_code": 0, "model_name": "RX-V685"}
        if path == "/system/getFeatures":
            return self.features
        if path == "/system/getNameText":
            if not self.names:
                return None
            return {"response_code": 0, "input_list": [{"id": "hdmi1", "text": "Apple TV"}, {"id": "hdmi2", "text": "PS5"}],
                    "sound_program_list": [{"id": "munich", "text": "Hall in Munich"}, {"id": "straight", "text": "Straight"}]}
        if path == "/main/getStatus":
            return s
        if path == "/main/setPower":
            s["power"] = query["power"]
        elif path == "/main/setInput":
            s["input"] = query["input"]
        elif path == "/main/setVolume":
            s["volume"] = int(query["volume"])
            s["actual_volume"]["value"] = -80.5 + s["volume"] / 2
        elif path == "/main/setMute":
            s["mute"] = query["enable"] == "true"
        elif path == "/main/setSoundProgram":
            s["sound_program"] = query["program"]
        elif path == "/main/setToneControl":
            for key in ("bass", "treble"):
                if key in query:
                    s["tone_control"][key] = int(query[key])
        else:
            return None
        return {"response_code": 0}

    def calls(self):
        return [r.full_url.split("/v1", 1)[1] for r in self.requests if "/v1/main/set" in r.full_url]


DESC = """<?xml version="1.0" encoding="utf-8"?>
<Unit_Description Version="1.2" Unit_Name="RX-V475">
 <Menu Func="Subunit" Title_1="Main Zone" YNC_Tag="Main_Zone">
  <Menu Func="Setup" Title_1="Setup">
   <Menu Func_Ex="Surround" Title_1="Surround">
    <Menu Title_1="Program">
     <Put_1 Func="Straight"><Cmd_1/></Put_1>
     <Put_2 Func="Sound_Program">
      <Param_1>
       <Direct Func="Hall in Munich">Hall in Munich</Direct>
       <Direct Func="Chamber">Chamber</Direct>
       <Direct Func="7ch Stereo">7ch Stereo</Direct>
      </Param_1>
     </Put_2>
    </Menu>
   </Menu>
  </Menu>
 </Menu>
</Unit_Description>"""


class Ync:
    def __init__(self, tone=True, desc=True):
        self.requests = []
        self.bodies = []
        self.tone = tone
        self.desc = desc
        self.s = {"power": "On", "input": "HDMI1", "volume": -400, "mute": "Off", "straight": "Off",
                  "program": "7ch Stereo", "bass": 0, "treble": -15}

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        path = urllib.parse.urlsplit(request.full_url).path
        if path == "/YamahaRemoteControl/desc.xml" and self.desc:
            return io.BytesIO(DESC.encode())
        if path != "/YamahaRemoteControl/ctrl" or request.data is None:
            raise _not_found(request)
        body = request.data.decode()
        self.bodies.append(body)
        root = ET.fromstring(body)
        if root.get("cmd") == "GET":
            return io.BytesIO(self.get(body).encode())
        self.put(root)
        return io.BytesIO(b'<YAMAHA_AV rsp="PUT" RC="0"></YAMAHA_AV>')

    def get(self, body):
        s = self.s
        if "<Config>" in body:
            inner = "<System><Config><Model_Name>RX-V475</Model_Name></Config></System>"
        elif "Input_Sel_Item" in body:
            inner = ("<Main_Zone><Input><Input_Sel_Item>"
                     "<Item_1><Param>HDMI1</Param><RW>RW</RW><Title>Apple TV  </Title></Item_1>"
                     "<Item_2><Param>AV1</Param><RW>RW</RW><Title></Title></Item_2>"
                     "<Item_3><Param>TUNER</Param><RW>R</RW><Title>TUNER</Title></Item_3>"
                     "</Input_Sel_Item></Input></Main_Zone>")
        elif "Basic_Status" in body:
            tone = (f"<Sound_Video><Tone><Bass><Val>{s['bass']}</Val><Exp>1</Exp><Unit>dB</Unit></Bass>"
                    f"<Treble><Val>{s['treble']}</Val><Exp>1</Exp><Unit>dB</Unit></Treble></Tone></Sound_Video>") if self.tone else ""
            inner = (f"<Main_Zone><Basic_Status><Power_Control><Power>{s['power']}</Power></Power_Control>"
                     f"<Volume><Lvl><Val>{s['volume']}</Val><Exp>1</Exp><Unit>dB</Unit></Lvl><Mute>{s['mute']}</Mute></Volume>"
                     f"<Input><Input_Sel>{s['input']}</Input_Sel></Input>"
                     f"<Surround><Program_Sel><Current><Straight>{s['straight']}</Straight><Enhancer>Off</Enhancer>"
                     f"<Sound_Program>{s['program']}</Sound_Program></Current></Program_Sel></Surround>"
                     f"{tone}</Basic_Status></Main_Zone>")
        else:
            return '<YAMAHA_AV rsp="GET" RC="3"></YAMAHA_AV>'
        return f'<YAMAHA_AV rsp="GET" RC="0">{inner}</YAMAHA_AV>'

    def put(self, root):
        s = self.s
        zone = root.find("Main_Zone")
        if zone.find("Power_Control/Power") is not None:
            s["power"] = zone.findtext("Power_Control/Power")
        if zone.find("Input/Input_Sel") is not None:
            s["input"] = zone.findtext("Input/Input_Sel")
        if zone.find("Volume/Lvl/Val") is not None:
            s["volume"] = int(zone.findtext("Volume/Lvl/Val"))
        if zone.find("Volume/Mute") is not None:
            s["mute"] = zone.findtext("Volume/Mute")
        current = zone.find("Surround/Program_Sel/Current")
        if current is not None:
            s["straight"] = current.findtext("Straight")
            if current.find("Sound_Program") is not None:
                s["program"] = current.findtext("Sound_Program")
        for key, tag in (("bass", "Bass"), ("treble", "Treble")):
            if zone.find(f"Sound_Video/Tone/{tag}/Val") is not None:
                s[key] = int(zone.findtext(f"Sound_Video/Tone/{tag}/Val"))
