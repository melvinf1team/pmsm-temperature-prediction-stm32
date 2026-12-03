PMSM Data Logging and Thermal Prediction on STM32
==================================================

This project covers PMSM motor data acquisition, thermal dataset creation,
preparation for NanoEdge AI Studio, and validation of an extrapolation model
directly on an STM32.

The documented test bench uses a **B-G473E-ZEST1S**, an **STDES-LVHP01** power
board, an **Omron D6T** infrared sensor, and a **DS18B20**. The
`d6t_temp_c` temperature is the target; motor measurements and the
DS18B20 temperature are the explanatory variables. A **TB-200S** controller
applies a fixed or variable powder-brake load from the PA5/DAC1_OUT2 command.

Recommended reading
-------------------

* :doc:`installation` to prepare Python, STM32CubeIDE, and both firmware projects;
* :doc:`bom` for test bench component references, prices, and supplier links;
* :doc:`cablage` before applying power;
* :doc:`utilisation` and :doc:`datalogging` to acquire raw CSV files;
* :doc:`pretraitement` to produce the training files (55-feature absolute,
  50-feature delta, or 20-feature thermal model);
* :doc:`validation_ia` to check feature parity, the model, and the serial stream,
  and to build the validation reports;
* `demo/README.md` for the full-screen workshop demo and its tutorial.

.. warning::

  The firmware permits up to 4500 rpm and 30 A. These software limits do not
  certify the motor or power stage. Check the wiring, cooling, mechanical
  mounting, power supply, and shutdown provisions before starting a run.
  Software does not replace the test bench's protective equipment.

Reference configuration
-----------------------

The repository contains two separate firmware projects:

* `firmware_acquisition/tets_motor_dewalt` for control from the dashboard;
* `firmware_validation` for on-device feature computation and inference.

The versioned NanoEdge AI export is a 20-input Ridge regression of the D6T
rise above the 26-minute DS18B20 EWMA, with ID `6b112f5e0aba10f68ba805f0`
(`APP_NEAI_TARGET = 2U`). The validation firmware runs at 10 Hz and also
supports the 55-input absolute and 50-input delta models of
:doc:`pretraitement`. A full-screen demo for workshops, with a ready-to-flash
`.hex` and a stand-alone `.exe`, is in `demo/`.

.. toctree::
   :maxdepth: 2
   :caption: Project documentation

   sommaire
   etat_projet
   installation
   architecture
   bom
   cablage
   utilisation
   datalogging
   pretraitement
   firmware
   validation_ia
   api
