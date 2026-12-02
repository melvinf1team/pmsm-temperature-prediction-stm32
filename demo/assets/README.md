# ST brand source files

Only the files the demo is built from are kept here. The complete brand kit
(print formats, other logo variants, every ST Core format, other Bloom videos)
stays with ST's brand team.

| Folder | Content | Used for |
|---|---|---|
| `logo/` | White horizontal wordmark, white ST symbol, *Let's make it happen.* payoff | Header logo, window and `.exe` icon, footer payoff, start-up image |
| `fonts/` | ST Core Light, Regular, Medium, SemiBold (`.ttf`) | All interface text |
| `video/` | ST Bloom logo animation, 8 s, Full HD | Start-up intro |
| `palette/` | *Primary*, *Secondary* and *Dos & don'ts* palette pages | Reference for the colors in `virtual_sensor_demo.py` |

`demo/tools/build_resources.py` turns these files into the light copies of
`demo/resources/`.
