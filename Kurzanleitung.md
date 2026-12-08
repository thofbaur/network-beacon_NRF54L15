# Grundlagen
- Installation der nRF Connect App auf dem Smartphone
- Installation einer IDE mit nRF Connect Extension (empfohlen: Visual Studio Code) -> installation des zephyr SDK (nrf leitet einen durch)
- Klonen des Repo https://github.com/thofbaur/network-beacon_NRF54L15
- Installation von Extraputty (oder vergleichbarem seriellem Logger; Wichtig, er muss mit Zeitstempel loggen; Putty alleine kann das nicht)
# Basistest:
- In VS Code öffnen von Network_Beacon_nrf54
- In der nRF Connect Extension im Bereich "Application" hinzufügen einer Build Configuration -> bei Board Target  nrf54l15dk/nrf54l15/cpuapp/ns  für das Development kit auswählen (eventuell bei Optimization level für Debugging auswählen)
- Development Kit anschließen und einschalten
- Unter Actions: "Flash"
- Das Board sollte alle 20s ganz kurz auf LED0 leuchten
- In der nRF Connect app sollte ein Device namens "DSA" auftauchen mit Nutzlast: <0x00FF> 0xC0
	FF steht für die ID, da die Adresse des DK noch nicht im Code enthalten ist, wird hier der Default FF gewählt. (du kannst die Adresse ergänzen, s.u.)
	C ist der Indikator für die Anzahl gespeicherter Kontakte. (Hier nicht 0, da eine Testfunktion in main.c den Speicher initial mit 100 Einträgen füllt)
# Erweiterter Test:
- Wie Basis nur als Board Target nrf54l15tag/nrf54l15/cpuapp/ns auswählen und vor dem flashen das DB auf den Debug Stecker des Development Kit stecken
- Wieder Flash und das Tag sollte alle 20s kurz blau blinken und mit Namen DSA erscheinen.
Kombitest:
- Tag wie oben
- Für ein DK den Ordner Network_Base_nrf54 öffnen
- Build Konfiguration für das DK erstellen.
- Putty (oder vergleichbaren Seriellen Leser) mit dem DK verbinden. Der COMport kann in Visual Studio unter connected Devices abgelesen werden. Hier sind 2 angegeben, einer ist für die sichere Partition, der andere der relevante. Geschwindigkeit 112500 
- Dann flashen. Es sollte u.a. eine Meldung erscheinen "Network Base ready. Press button0 to scan
- Button0 am DK drücken. in der Konsole sollten die übermittelten Daten erscheinen

# Fleet key (Release 2.0)
- Every beacon build needs the fleet key: create `Network_Beacon_nrf54/fleet_key.conf` with the line `CONFIG_DSA_FLEET_KEY="<32 hex digits>"` before the first build (never commit it). Without it the build stops. See `Production_HowTo.md`.
- The same 32 hex digits go into `%APPDATA%\DSA\fleet_key.hex` on the station laptop.

# Setting parameters (Release 2.0)
- The Control DK (`Network_Control_nrf54`, `DSZ`) is retired; tags from Release 2.0 ignore `DSZ`.
- Start the laptop station: `python Network_Logger+BT_PC/station_gui.py`, tab *Control*.
- Check the fleet key fingerprint (shown on the page; an RTT build of the tag prints the same at boot).
- Choose the type (DSA or DSL), enter the new values, press *Send*. Every tag in range gets the set over a short connection of its own (about 2 s per tag) and answers *applied* or why it rejected it; tags out of range get it when they are heard again, until *Stop sending*. The *Beacons* table shows which tag runs which version and the last answer.
- No address needs to be added to `radio_ids.c`: the tags check the set's signature.

# Beacon state after a readout (Release 2.0)
- Tab *Beacon states* of the station shows for each tag its firmware, the number of boots, the last reset (a *watchdog* reset is marked red: the tag hung and restarted itself) and the contacts it had to discard because its storage was full (marked red if not 0).
- The tags restart themselves about 1 minute after a hang (watchdog); contacts not yet written to flash are lost then, the rest stays.

# Self-report and cancel (Release 2.0)
- Hold the button for 3 s: the tag stores a self-report and lights its LED for 2 s.
- For the next 30 s a second 3 s press stores nothing. Pressed by mistake? Push the button 3 times within 2 s during these 30 s: the tag blinks 3 times and stores a cancel record, read out together with the self-reports (`Self-report cancelled: <time of the report>` in the log). After the cancel a new self-report can be made at once.
- A tag with unread self-reports or cancels is read out at the next readout, even below the station's level.
