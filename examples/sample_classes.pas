{ pcb-automation class script
  Project: Sample High Speed Board
  Run with a PCB document focused: DXP > Run Script > CreatePcbClasses.
  Creates the Net Class, Differential Pair Class and Layer Class names
  used by the imported .RUL scopes.
  Copper index 1 is eTopLayer, the last index is eBottomLayer,
  and the indexes between them are eMidLayer1 upward.
  Pair objects are not created; only the pair class and its pair names.
}

Function EnsureClass(Board : IPCB_Board; Kind : TClassMemberKind; ClassName : String; Var WasCreated : Boolean) : IPCB_ObjectClass;
Var
  Iterator : IPCB_BoardIterator;
  Existing : IPCB_ObjectClass;
Begin
  WasCreated := False;
  Result := Nil;
  Iterator := Board.BoardIterator_Create;
  Iterator.SetState_FilterAll;
  Iterator.AddFilter_ObjectSet(MkSet(eClassObject));
  Existing := Iterator.FirstPCBObject;
  While Existing <> Nil Do
  Begin
    If (Existing.MemberKind = Kind) And (Existing.Name = ClassName) Then
    Begin
      Result := Existing;
      Board.BoardIterator_Destroy(Iterator);
      Exit;
    End;
    Existing := Iterator.NextPCBObject;
  End;
  Board.BoardIterator_Destroy(Iterator);

  PCBServer.PreProcess;
  Try
    Result := PCBServer.PCBClassFactoryByClassMember(Kind);
    If Result = Nil Then Exit;
    Result.SuperClass := False;
    Result.Name := ClassName;
    Board.AddPCBObject(Result);
    WasCreated := True;
  Finally
    PCBServer.PostProcess;
  End;
End;

Procedure CreatePcbClasses;
Var
  Board : IPCB_Board;
  ObjClass : IPCB_ObjectClass;
  WasCreated : Boolean;
  CreatedCount : Integer;
  UpdatedCount : Integer;
Begin
  Board := PCBServer.GetCurrentPCBBoard;
  If Board = Nil Then
  Begin
    ShowMessage('Open a PCB document before running this script.');
    Exit;
  End;

  CreatedCount := 0;
  UpdatedCount := 0;

  { Net class Mains_HV }
  ObjClass := EnsureClass(Board, eClassMemberKind_Net, 'Mains_HV', WasCreated);
  If ObjClass = Nil Then
  Begin
    ShowMessage('Could not create class Mains_HV.');
    Exit;
  End;
  If WasCreated Then
    CreatedCount := CreatedCount + 1
  Else
    UpdatedCount := UpdatedCount + 1;

  PCBServer.PreProcess;
  Try
    ObjClass.AddMemberByName('L');
    ObjClass.AddMemberByName('N');
  Finally
    PCBServer.PostProcess;
  End;

  { Net class SELV_LV }
  ObjClass := EnsureClass(Board, eClassMemberKind_Net, 'SELV_LV', WasCreated);
  If ObjClass = Nil Then
  Begin
    ShowMessage('Could not create class SELV_LV.');
    Exit;
  End;
  If WasCreated Then
    CreatedCount := CreatedCount + 1
  Else
    UpdatedCount := UpdatedCount + 1;

  PCBServer.PreProcess;
  Try
    ObjClass.AddMemberByName('VCC_3V3');
    ObjClass.AddMemberByName('GND');
  Finally
    PCBServer.PostProcess;
  End;

  { Net class Mains_HighCurrent }
  ObjClass := EnsureClass(Board, eClassMemberKind_Net, 'Mains_HighCurrent', WasCreated);
  If ObjClass = Nil Then
  Begin
    ShowMessage('Could not create class Mains_HighCurrent.');
    Exit;
  End;
  If WasCreated Then
    CreatedCount := CreatedCount + 1
  Else
    UpdatedCount := UpdatedCount + 1;

  PCBServer.PreProcess;
  Try
    ObjClass.AddMemberByName('VBUS');
  Finally
    PCBServer.PostProcess;
  End;

  { Differential pair class usbdiff }
  ObjClass := EnsureClass(Board, eClassMemberKind_DifferentialPair, 'usbdiff', WasCreated);
  If ObjClass = Nil Then
  Begin
    ShowMessage('Could not create class usbdiff.');
    Exit;
  End;
  If WasCreated Then
    CreatedCount := CreatedCount + 1
  Else
    UpdatedCount := UpdatedCount + 1;

  PCBServer.PreProcess;
  Try
    ObjClass.AddMemberByName('USB_DP');
  Finally
    PCBServer.PostProcess;
  End;

  { Layer class HighSpeed_Layers }
  ObjClass := EnsureClass(Board, eClassMemberKind_Layer, 'HighSpeed_Layers', WasCreated);
  If ObjClass = Nil Then
  Begin
    ShowMessage('Could not create class HighSpeed_Layers.');
    Exit;
  End;
  If WasCreated Then
    CreatedCount := CreatedCount + 1
  Else
    UpdatedCount := UpdatedCount + 1;

  PCBServer.PreProcess;
  Try
    ObjClass.AddLayerMember(eTopLayer);
    ObjClass.AddLayerMember(eBottomLayer);
  Finally
    PCBServer.PostProcess;
  End;

  ShowMessage('PCB classes ready. Created ' + IntToStr(CreatedCount) + ', existing ' + IntToStr(UpdatedCount) + '.');
End;

