// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;
// MODEL (bukan kontrak asli) untuk assert EHR.sol:419, 438, 451, 463, 475 di grantFamily, requestFamilyAccess,
// approveFamilyRequest, rejectFamilyRequest, revokeFamily. Disederhanakan: tautan keluarga hanya dua boolean per wallet
// (pasien dan relasi dihilangkan karena tidak mempengaruhi invarian); urutan perubahan flag sama dengan EHR.sol.
contract ModelFamily {
    struct Link { bool active; bool pending; }
    mapping(address => Link) links;
    function grantFamily(address w) public {
        Link storage l = links[w];
        if (l.active) revert("AccessAlreadyActive");
        l.active = true; l.pending = false;
        assert(!(l.active && l.pending));
    }
    function requestFamilyAccess(address w) public {
        Link storage l = links[w];
        if (l.active) revert("AccessAlreadyActive");
        if (l.pending) revert("RequestAlreadyPending");
        l.pending = true;
        assert(!(l.active && l.pending));
    }
    function approveFamilyRequest(address w) public {
        Link storage l = links[w];
        if (!l.pending) revert("NoPendingRequest");
        l.pending = false; l.active = true;
        assert(!(l.active && l.pending));
    }
    function rejectFamilyRequest(address w) public {
        Link storage l = links[w];
        if (!l.pending) revert("NoPendingRequest");
        l.pending = false;
        assert(!(l.active && l.pending));
    }
    function revokeFamily(address w) public {
        Link storage l = links[w];
        if (!l.active) revert("NoActiveAccess");
        l.active = false;
        assert(!(l.active && l.pending));
    }
}
