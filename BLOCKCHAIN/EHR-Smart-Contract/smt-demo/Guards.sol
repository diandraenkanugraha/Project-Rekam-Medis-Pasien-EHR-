// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
// Uji: apakah SMTChecker menghormati "penjaga" (guard) yang berbeda-beda sebelum assert yang SAMA?
contract Guards {
    error Nol();
    // A: penjaga custom error (gaya EHR.sol). assert seharusnya selalu benar.
    function aCustomError(uint x) public pure { if (x == 0) revert Nol(); assert(x != 0); }
    // B: penjaga require. assert seharusnya selalu benar.
    function bRequire(uint x) public pure { require(x != 0); assert(x != 0); }
    // C: penjaga revert dengan string. assert seharusnya selalu benar.
    function cRevertString(uint x) public pure { if (x == 0) revert("nol"); assert(x != 0); }
    // D: KONTROL tanpa penjaga. assert memang bisa dilanggar (x == 0).
    function dTanpaPenjaga(uint x) public pure { assert(x != 0); }
}
